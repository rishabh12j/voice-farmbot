/** Every tool head's job, asked for in words and seen on the page. */
import { type Page, expect, test } from "@playwright/test";

import { job, open, say, state, stubAI } from "./helpers.ts";

const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const garden = (page: Page) => page.getByRole("region", { name: "My garden" });
const mine = async (page: Page) => ((await state(page)) as any).my as { plants: Record<string, { kind: string; growth: number }>; weeds: object };
interface Drawn { drawn: Record<string, number>; heights: Record<string, number> }
const drawn = (page: Page) => page.evaluate(() => (window as any).growmate.garden()) as Promise<Drawn>;

async function openMine(page: Page) {
  await open(page);
  await button(page, "My garden").click();
  await expect(page.locator("body")).toHaveAttribute("data-place", "mine", { timeout: 30_000 });
}
/** Carry on from my garden with something about it changed. */
async function change(page: Page, settings: object, progress: object = {}) {
  await page.evaluate(([s, p]) => {
    const growmate = (window as any).growmate;
    const garden = { ...JSON.parse(growmate.save()), ...s };
    garden.progress = { ...garden.progress, ...p };
    return growmate.load(JSON.stringify(garden));
  }, [settings, progress] as const);
  await expect(page.locator("body")).toHaveAttribute("data-place", "mine", { timeout: 30_000 });
}
const success = (page: Page) => expect.poll(async () => (await state(page)).result?.status, { timeout: 90_000 }).toBe("success");

test("seeds sown by voice show as mounds, and come up as seedlings", async ({ page }) => {
  test.slow();
  await stubAI(page, { "Sow two basil": job("sow_seeds", "two basil", "Sowing two basil.") });
  await openMine(page);
  await change(page, { weather: "mild", day_s: 600 });
  await button(page, "4×").click();
  await say(page, "Sow two basil");
  await expect(page.locator(".chose")).toContainText("sow seeds: two basil");
  await success(page);
  await expect(page.getByRole("log")).toContainText("I went through sowing 2 basil seeds. I can't see the seeds themselves");
  const { drawn: now, heights } = await drawn(page);
  expect([now.seeds, now.Basil]).toEqual([2, 3]);
  expect(heights["13"]).toBeLessThan(0.08);

  const steps = page.locator(".work");
  for (const words of ["Put on the seeder", "Go to the seed tray", "Turn the suction on", "Lower the seed into the soil", "Put it on the map"])
    await expect(steps).toContainText(words);
  await expect(steps).not.toContainText(/NotStopped|Gave up|LogSown|Suction(On|Off)|\.tray|\.sow|\(\d/);

  await button(page, "Next morning").click();
  await expect.poll(async () => (await drawn(page)).drawn.Basil, { timeout: 60_000 }).toBe(5);
  expect((await drawn(page)).drawn.seeds ?? 0).toBe(0);
});

test("a sown seed has a card that says what it is", async ({ page }) => {
  await stubAI(page);
  await openMine(page);
  const growth = Array(12).fill(0.5);
  await change(page, { day_s: 600 }, { growth: [-0.1, ...growth.slice(1)], moisture: Array(12).fill(0.9) });
  await button(page, "Pause days").click();
  const at = await page.evaluate(() => (window as any).growmate.spot(1));
  await page.mouse.click(at.x, at.y);
  await expect(page.locator(".plant-card")).toContainText("Just sown");
  await expect(page.locator(".plant-card")).not.toContainText("%");
});

test("weeding steps are in plain words", async ({ page }) => {
  test.slow();
  await stubAI(page);
  await openMine(page);
  await change(page, { weather: "mild", day_s: 600 }, { weeds: [[750, 460]] });
  await button(page, "4×").click();
  await button(page, "Clear the weeds").click();
  await success(page);
  const steps = page.locator(".work");
  for (const words of ["Go over the weed", "Lower the weeder into the soil", "Lift the weeder"]) await expect(steps).toContainText(words);
  await expect(steps).not.toContainText(/OverWeed|Plunge|LogWeeder|\(\d/);
});

test("the robot's last words are in sight when it has finished", async ({ page }) => {
  await page.setViewportSize({ width: 1400, height: 860 });
  await stubAI(page, { "Check the basil": job("check_sensor", "basil", "Checking the basil.") });
  await openMine(page);
  await button(page, "4×").click();
  await say(page, "Check the basil");
  await success(page);
  await expect(page.locator(".talk p").last()).toContainText("soil");
  await expect(page.locator(".talk p").last()).toBeInViewport({ ratio: 1 }); // the garden card grows back below it
});

/** How many clearly different colours a picture in the conversation has. */
const colours = (page: Page) => page.locator(".talk img").last().evaluate(async (image: HTMLImageElement) => {
  await image.decode();
  const pen = Object.assign(document.createElement("canvas"), { width: 60, height: 45 }).getContext("2d")!;
  pen.drawImage(image, 0, 0, 60, 45);
  const { data } = pen.getImageData(0, 0, 60, 45);
  const seen = new Set<number>();
  let green = 0;
  for (let i = 0; i < data.length; i += 4) {
    seen.add((data[i] >> 4) * 256 + (data[i + 1] >> 4) * 16 + (data[i + 2] >> 4));
    if (data[i + 1] > data[i] * 1.15 && data[i + 1] > data[i + 2] * 1.15) green++;
  }
  return { seen: seen.size, green };
});

test("a photo of a plant appears in the conversation", async ({ page }) => {
  await stubAI(page, { "Take a photo of the tomatoes": job("photo", "tomatoes", "Smile!") });
  await open(page);
  await button(page, "4×").click();
  await say(page, "Take a photo of the tomatoes");
  await success(page);
  await expect(page.getByRole("img", { name: "A photo from above the tomato" })).toBeVisible();
  const { seen, green } = await colours(page);
  expect(seen).toBeGreaterThan(20);
  expect(green).toBeGreaterThan(40); // the plant is in it
  await expect(page.locator(".talk p").last()).toHaveText("Here's a photo from above the tomato.");
  await expect(page.locator(".work")).toContainText("Take the photo");
});

test("on a phone the whole photo fits above the buttons", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 664 });
  await stubAI(page, { "Take a photo of the tomatoes": job("photo", "tomatoes", "Smile!") });
  await open(page);
  await button(page, "4×").click();
  await say(page, "Take a photo of the tomatoes");
  await success(page);
  await expect(page.locator(".talk p").last()).toHaveText("Here's a photo from above the tomato.");
  await expect(page.locator(".talk img")).toBeInViewport({ ratio: 0.98 });
  await expect(page.locator(".talk p").last()).toBeInViewport({ ratio: 0.98 });
});

test("the whole bed's picture doesn't have the robot in it, and the view comes back", async ({ page }) => {
  await stubAI(page, { "Show me the whole bed": job("panorama", null, "One moment.") });
  await openMine(page);
  await button(page, "4×").click();
  const size = () => page.locator("canvas").evaluate((c: HTMLCanvasElement) => [c.width, c.height]);
  const before = await size();
  await say(page, "Show me the whole bed");
  await success(page);
  await expect(page.getByRole("img", { name: "A picture of the whole bed" })).toBeVisible();
  expect((await colours(page)).seen).toBeGreaterThan(20);
  expect(await size()).toEqual(before);
});

test("checking every plant's soil says which are dry", async ({ page }) => {
  test.slow();
  await stubAI(page, { "Check the moisture": job("check_moisture", null, "Checking.") });
  await openMine(page);
  await change(page, { weather: "mild", day_s: 600 });
  await button(page, "4×").click();
  await say(page, "Check the moisture");
  await success(page);
  await expect(page.locator(".talk p").last()).toContainText(/all 12 plants\. .* dry\. To water them/);
});

test("how the garden is doing is answered without the AI", async ({ page }) => {
  await page.route("**/api/classify", (route) => route.abort());
  await openMine(page);
  await say(page, "How is my garden doing?");
  await expect(page.locator(".talk p").last()).toContainText(/Day 1, and it's \w+\. .* need water\. .*There are 2 weeds\./);
  await expect(page.locator(".chose")).toBeHidden(); // no AI chose this
});

test("the weeds can be cleared on day 1", async ({ page }) => {
  test.slow();
  await stubAI(page);
  await openMine(page);
  expect((await drawn(page)).drawn.Nettle).toBe(2);
  await button(page, "4×").click();
  await say(page, "Clear the weeds");
  await success(page);
  expect(Object.keys((await mine(page)).weeds)).toEqual([]);
});

test("Stop on the way to My garden cancels what was asked", async ({ page }) => {
  await stubAI(page, { "Sow a basil": job("sow_seeds", "a basil", "Sowing.") });
  await page.route("**/gen/parts.json", async (route) => {
    await new Promise((later) => setTimeout(later, 1500));
    await route.continue();
  });
  await open(page);
  await say(page, "Sow a basil");
  await button(page, "Yes").click();
  await button(page, "Stop").click();
  await expect(page.locator("body")).toHaveAttribute("data-place", "mine", { timeout: 30_000 });
  await page.waitForTimeout(1500);
  const now = await state(page);
  expect([now.running, now.steps.length]).toEqual([false, 0]);
  await expect(page.locator(".talk p").last()).toContainText("I stopped");
});

for (const how of ["the button", "saying yes"])
  test(`the Demo Greenhouse offers to sow in My garden, by ${how}`, async ({ page }) => {
    test.slow();
    await stubAI(page, { "Sow a basil": job("sow_seeds", "a basil", "Sowing.") });
    await open(page);
    await say(page, "Sow a basil");
    await expect(page.locator(".talk p").last()).toContainText("Shall I open it and do that there?");
    await expect(page.locator("body")).not.toHaveAttribute("data-place", "mine");
    if (how === "the button") await button(page, "Yes").click();
    else await say(page, "yes please");
    await expect(page.locator("body")).toHaveAttribute("data-place", "mine", { timeout: 30_000 });
    await button(page, "4×").click();
    await success(page);
    expect(Object.keys((await mine(page)).plants)).toHaveLength(13);
  });
