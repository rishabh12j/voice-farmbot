import { type Page, expect, test } from "@playwright/test";

import { open, say, state, stubAI } from "./helpers.ts";

test.beforeEach(async ({ page }) => stubAI(page));

const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const garden = (page: Page) => page.getByRole("region", { name: "My garden" });
const mine = async (page: Page) => ((await state(page)) as any).my as { hour: number; weeds: Record<string, [number, number]>; plants: object };
interface Drawn { drawn: Record<string, number>; soil: number[]; sky: { rain: boolean; streak: number; sun: number[] }; signs: { weeds: number[] } }
const drawn = (page: Page) => page.evaluate(() => (window as any).growmate.garden()) as Promise<Drawn>;

/** My garden, with some settings or progress changed. */
async function openWith(page: Page, settings: object, progress: object = {}) {
  await open(page);
  if ((await page.locator("body").getAttribute("data-place")) !== "mine") await button(page, "My garden").click();
  await expect(page.locator("body")).toHaveAttribute("data-place", "mine", { timeout: 30_000 });
  await change(page, settings, progress);
}
async function change(page: Page, settings: object, progress: object = {}) {
  await page.evaluate(([s, p]) => {
    const growmate = (window as any).growmate;
    const garden = { ...JSON.parse(growmate.save()), ...s };
    garden.progress = { ...garden.progress, ...p };
    return growmate.load(JSON.stringify(garden));
  }, [settings, progress] as const);
  await expect(page.locator("body")).toHaveAttribute("data-place", "mine", { timeout: 30_000 });
}
const WEEDS = [[750, 460], [1500, 780]];

test("weeds are drawn and counted, and the robot clears them", async ({ page }) => {
  test.slow();
  await openWith(page, { weather: "mild", day_s: 600 }, { weeds: WEEDS });
  await expect(garden(page)).toContainText("2. They slow the plants near them.");
  await expect.poll(async () => (await drawn(page)).drawn.Nettle).toBe(2);
  expect((await drawn(page)).signs.weeds).toHaveLength(2);
  await button(page, "Clear the weeds").click();
  await expect.poll(async () => (await state(page)).result?.status, { timeout: 90_000 }).toBe("success");
  await expect(page.getByRole("log")).toContainText("I can't tell whether they came out");
  await expect(garden(page)).toContainText("None. 2 cleared so far.");
  const after = await drawn(page);
  expect([after.drawn.Nettle ?? 0, after.signs.weeds]).toEqual([0, []]);
  expect(Object.keys((await mine(page)).plants)).toHaveLength(12);
});

test("each kind of weather looks different, and Maynooth keeps its own", async ({ page }) => {
  test.slow();
  await openWith(page, { weather: "rainy" });
  await expect(garden(page)).toContainText("Rainy today");
  await expect.poll(async () => (await drawn(page)).sky.rain).toBe(true);
  const falling = (await drawn(page)).sky.streak;
  await expect.poll(async () => (await drawn(page)).sky.streak).not.toBe(falling);
  await change(page, { weather: "hot" });
  await expect(garden(page)).toContainText("Hot today");
  await expect.poll(async () => (await drawn(page)).sky.rain).toBe(false);
  await change(page, { weather: "rainy", soil: "clay" });
  await expect.poll(async () => (await drawn(page)).sky.rain).toBe(true);
  await button(page, "Maynooth garden").click();
  await expect(page.locator("body")).toHaveAttribute("data-place", "maynooth", { timeout: 30_000 });
  const there = await drawn(page);
  expect([there.sky.rain, there.soil, there.drawn.Nettle ?? 0]).toEqual([false, [1, 1, 1], 0]);
});

test("the sun crosses the bed during the day", async ({ page }) => {
  await openWith(page, { weather: "mild", day_s: 600 }, { tick: 10 });
  await expect.poll(async () => (await drawn(page)).sky.sun[0]).toBeLessThan(0);
  await change(page, {}, { tick: 220 });
  await expect.poll(async () => (await drawn(page)).sky.sun[0]).toBeGreaterThan(3);
});

test("with reduced motion, the sun and the rain keep still", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await openWith(page, { weather: "rainy", day_s: 600 }, { tick: 10 });
  const { sky } = await drawn(page);
  expect(sky.rain).toBe(true);
  await page.waitForTimeout(500);
  expect((await drawn(page)).sky.streak).toBe(sky.streak);
  await change(page, {}, { tick: 220 });
  expect((await drawn(page)).sky.sun).toEqual(sky.sun);
});

test("each kind of soil has its own colour", async ({ page }) => {
  await openWith(page, { soil: "sandy" });
  const seen = [(await drawn(page)).soil];
  await button(page, "Change the garden").click();
  for (const soil of ["loam", "clay"]) {
    await garden(page).getByLabel("Soil").selectOption(soil);
    await expect.poll(async () => (await drawn(page)).soil).not.toEqual(seen.at(-1));
    seen.push((await drawn(page)).soil);
  }
  expect(new Set(seen.map(String)).size).toBe(3);
});
