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
