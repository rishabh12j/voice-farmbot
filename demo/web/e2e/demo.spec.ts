import { expect, test } from "@playwright/test";

import { distance, finished, open, say, state, stubAI } from "./helpers.ts";

test.beforeEach(async ({ page }) => stubAI(page));

test("water the marigolds: asks first, then waters all six", async ({ page }) => {
  await open(page);
  const before = await state(page);
  await say(page, "water the marigolds");
  await expect(page.getByText("Should I water all 6 marigolds?")).toBeVisible();
  expect(distance((await state(page)).position, before.position)).toBeLessThan(1);
  await page.getByRole("button", { name: "4×" }).click();
  await page.getByRole("button", { name: "Yes" }).click();
  const result = await finished(page);
  expect(result.status).toBe("success");
  const after = await state(page);
  const watered = Object.keys(after.moisture).filter((i) => after.moisture[i] !== before.moisture[i]);
  expect(watered.map(Number).sort((a, b) => a - b)).toEqual([12, 13, 14, 15, 16, 17]);
  await expect(page.getByRole("log")).toContainText("Done watering 6 marigolds");
});

test("saying no to the question leaves the robot alone", async ({ page }) => {
  await open(page);
  await say(page, "water the marigolds");
  await page.getByRole("button", { name: "No", exact: true }).click();
  await expect(page.getByRole("button", { name: "Yes" })).toBeHidden();
  await page.waitForTimeout(500);
  expect((await state(page)).running).toBe(false);
});

test("a plant that isn't there: the robot stays put", async ({ page }) => {
  await open(page);
  const before = await state(page);
  await say(page, "water the begonias");
  await expect(page.getByRole("log")).toContainText("I don't see any begonias");
  expect(distance((await state(page)).position, before.position)).toBeLessThan(1);
});

test("STOP freezes the robot within half a second, and reset lets it carry on", async ({ page }) => {
  await open(page);
  await say(page, "How is the basil doing?");
  await expect.poll(async () => (await state(page)).position.y, { timeout: 30_000 }).toBeGreaterThan(200);
  await page.getByRole("button", { name: "Stop" }).click();
  await page.waitForTimeout(500);
  const at = await state(page);
  expect(at.stopped).toBe(true);
  expect(at.running).toBe(false);
  await page.waitForTimeout(1500);
  expect(distance((await state(page)).position, at.position)).toBeLessThan(5);

  await say(page, "Turn on the lights");
  await expect(page.getByRole("log")).toContainText("Press reset");
  await page.getByRole("button", { name: "Reset" }).click();
  await say(page, "Turn on the lights");
  await expect(page.getByRole("log")).toContainText("Lights on!");
});

test("a hidden tab pauses the garden instead of failing the job", async ({ page }) => {
  await open(page);
  await say(page, "How is the basil doing?");
  await expect.poll(async () => (await state(page)).position.y, { timeout: 30_000 }).toBeGreaterThan(200);
  const hide = (hidden: boolean) =>
    page.evaluate((h) => {
      Object.defineProperty(document, "hidden", { value: h, configurable: true });
      document.dispatchEvent(new Event("visibilitychange"));
    }, hidden);
  await hide(true);
  await page.waitForTimeout(200);
  const at = await state(page);
  await page.waitForTimeout(5000);
  expect(distance((await state(page)).position, at.position)).toBe(0);
  await hide(false);
  await page.getByRole("button", { name: "4×" }).click();
  expect((await finished(page)).status).toBe("success");
});

test("the steps shown are the behaviour tree's, and end up done", async ({ page }) => {
  await open(page);
  await page.getByRole("button", { name: "4×" }).click();
  await say(page, "My knees hurt, please water the spearmint");
  await expect(page.getByText("The AI chose")).toContainText("water: spearmint");
  const steps = page.getByRole("list", { name: "Robot steps" });
  await expect(steps).toContainText("Spearmint #5 is inside the safe area");
  await finished(page);
  await expect(steps.locator("[data-status=waiting]")).toHaveCount(0);
  await expect(steps.locator("[data-status=success]").first()).toBeVisible();
});

for (const [screen, width, height] of [["laptop", 1440, 900], ["phone", 390, 844]] as const)
  test(`the step in progress stays in view on a ${screen}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await open(page);
    await page.getByRole("button", { name: "4×" }).click();
    await say(page, "Water the dry marigolds");
    // Far enough down the list that it has to scroll.
    await page.waitForFunction(
      () => (window as any).growmate.state().steps.filter((s: any) => s.status === "success").length > 40,
      null, { timeout: 60_000 },
    );
    const running = page.getByRole("list", { name: "Robot steps" }).locator("[data-status=running]");
    for (let i = 0; i < 5; i++) {
      await expect(running).toBeInViewport({ ratio: 0.9, timeout: 3000 });
      await page.waitForTimeout(400);
    }
  });

test("FarmBot is credited, and its licence comes with its parts", async ({ page }) => {
  await open(page);
  await page.getByText("About this demo").click();
  const link = page.getByRole("link", { name: "MIT licence" });
  await expect(link).toBeVisible();
  const licence = await (await page.request.get(new URL((await link.getAttribute("href"))!, page.url()).href)).text();
  expect(licence).toContain("Copyright (c) 2018 Farmbot.io");
});

test("the plant photos and models are credited, with Helios's licence", async ({ page }) => {
  await open(page);
  await page.getByText("About this demo").click();
  const link = page.getByRole("link", { name: "credits" });
  await expect(link).toBeVisible();
  const at = new URL((await link.getAttribute("href"))!, page.url()).href;
  const credits = await (await page.request.get(at)).text();
  for (const name of ["Helios", "Jennifer C.", "Cbaile19", "Poly Haven"]) expect(credits).toContain(name);
  const licence = await (await page.request.get(new URL("helios-license.txt", at).href)).text();
  expect(licence).toContain("GNU LESSER GENERAL PUBLIC LICENSE");
});

test("the label doesn't cover the robot on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page);
  await say(page, "Water the dry marigolds");
  const label = page.locator(".follow-label");
  await expect(label).toBeVisible();
  const box = (await label.boundingBox())!;
  const top = await page.evaluate(() => (window as any).growmate.robotTop());
  expect(box.y + box.height).toBeLessThanOrEqual(top + 1);
  const tag = (await page.getByText("Simulation", { exact: true }).boundingBox())!;
  expect(box.x + box.width <= tag.x || box.y >= tag.y + tag.height).toBe(true);
});

test("everything comes from this site", async ({ page }) => {
  const hosts = new Set<string>();
  page.on("request", (r) => {
    if (r.url().startsWith("http")) hosts.add(new URL(r.url()).host);
  });
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  await open(page);
  expect([...hosts]).toEqual([new URL(page.url()).host]);
  expect(errors).toEqual([]);
});

test("on a phone, STOP and the garden are both on screen", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 780 });
  await open(page);
  for (const box of [page.getByRole("button", { name: "Stop" }), page.locator("canvas")])
    await expect(box).toBeInViewport({ ratio: 0.9 });
  const [garden, buttons] = await Promise.all(["canvas", ".view-controls"].map((s) => page.locator(s).boundingBox()));
  expect(buttons!.height / garden!.height).toBeLessThan(0.2);
  const wide = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  expect(wide).toBe(false);
});

test("every plant in the map is drawn with a model of its own kind", async ({ page }) => {
  await open(page);
  const garden = await page.evaluate(() => (window as any).growmate.garden());
  expect(garden.drawn).toEqual({
    Tomato: 15, Scallion: 14, Lettuce_little_gem: 8, "Mixed Pepper": 8, Marigold: 6, Basil: 4, Spearmint: 1,
  });
});

test("watering darkens the soil around that plant, and nowhere else", async ({ page }) => {
  await open(page);
  const wetness = () => page.evaluate(() => (window as any).growmate.garden().wetness) as Promise<Record<string, number>>;
  // The drawn soil starts as wet as the garden says it is.
  const before = await wetness();
  const moisture = (await state(page)).moisture;
  for (const [index, wet] of Object.entries(before)) expect(Math.abs(wet - moisture[index]), index).toBeLessThan(0.06);

  await page.getByRole("button", { name: "4×" }).click();
  await say(page, "My knees hurt, please water the spearmint");
  expect((await finished(page)).status).toBe("success");
  const after = await wetness();
  const watered = Object.keys(after).filter((i) => after[i] - before[i] > 0.05);
  expect(watered).toHaveLength(1);
});
