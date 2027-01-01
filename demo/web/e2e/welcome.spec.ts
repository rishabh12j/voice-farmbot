import { type Page, expect, test } from "@playwright/test";

import { finished, job, say, state, stubAI } from "./helpers.ts";

test.beforeEach(async ({ page }) => stubAI(page));

const button = (page: Page, name: string | RegExp) => page.getByRole("button", { name, exact: true });
const welcome = (page: Page) => page.getByRole("dialog");
const steps = (page: Page) => page.getByRole("region", { name: "First steps" });
const ready = (page: Page) => expect(page.locator("body")).toHaveAttribute("data-ready", "true", { timeout: 60_000 });
const inPlace = (page: Page, place: string) => expect(page.locator("body")).toHaveAttribute("data-place", place, { timeout: 30_000 });
const mine = async (page: Page) => ((await state(page)) as any).my;
async function visit(page: Page) {
  await page.goto("/");
  await ready(page);
}
async function play(page: Page, start: RegExp) {
  await button(page, "Play").click();
  await button(page, start).click();
  await inPlace(page, "mine");
}

test("a choice made while the robot loads is kept, and the garden opens by itself", async ({ page }) => {
  let go = () => {};
  const held = new Promise<void>((resolve) => (go = resolve));
  await page.route("**/gen/brain.zip", async (route) => (await held, route.continue()));
  await page.goto("/");
  await expect(welcome(page)).toContainText("A garden robot you can talk to");
  await expect(welcome(page)).toContainText("Getting the robot ready");
  await button(page, "Play").click();
  await button(page, /^Salad bed/).click();
  await expect(welcome(page)).toContainText("opens by itself");
  go();
  await inPlace(page, "mine");
  await expect(welcome(page)).toBeHidden();
  expect(Object.keys((await mine(page)).plants)).toHaveLength(12);
});

test("Look around opens the Demo Greenhouse", async ({ page }) => {
  await visit(page);
  await button(page, "Look around").click();
  await expect(welcome(page)).toBeHidden();
  expect(await mine(page)).toBeUndefined();
  await say(page, "Turn on the lights");
  await expect(page.getByRole("log")).toContainText("Lights on!");
});

test("the three first steps do what they say, tick off, and don't come back", async ({ page }) => {
  await visit(page);
  await play(page, /^Salad bed/);
  await expect(steps(page)).toBeVisible();
  await button(page, "4×").click();
  await steps(page).getByRole("button", { name: "Ask the robot to water the dry plants" }).click();
  expect((await finished(page)).status).toBe("success");
  await expect(steps(page).getByText("Done:")).toHaveCount(1);
  const before = Object.keys((await mine(page)).plants).length;
  await steps(page).getByRole("button", { name: "Ask it to sow some basil" }).click();
  await expect.poll(async () => Object.keys((await mine(page)).plants).length, { timeout: 75_000 }).toBe(before + 3);
  await expect(steps(page).getByText("Done:")).toHaveCount(2);
  await expect.poll(async () => (await state(page)).running, { timeout: 30_000 }).toBe(false);
  await steps(page).getByRole("button", { name: "Skip to tomorrow morning" }).click();
  await expect(steps(page)).toContainText("That's the basics");
  await button(page, "Got it").click();
  await expect(steps(page)).toBeHidden();
  await page.reload();
  await ready(page);
  await button(page, "Start a new garden").click();
  await button(page, /^Salad bed/).click();
  await expect.poll(async () => (await mine(page))?.day, { timeout: 30_000 }).toBe(1);
  await expect(steps(page)).toBeHidden();
});

test("the first steps can be skipped, and an empty bed starts with sowing", async ({ page }) => {
  await visit(page);
  await play(page, /^Empty bed/);
  await expect(steps(page).getByRole("listitem").first()).toContainText("sow some basil");
  await steps(page).getByRole("button", { name: "Skip these" }).click();
  await expect(steps(page)).toBeHidden();
});

test("coming back offers to continue, and time waits until you do", async ({ page }) => {
  await visit(page);
  await play(page, /^Salad bed/);
  await button(page, "Next morning").click();
  await expect.poll(async () => (await mine(page)).day).toBe(2);
  await page.reload();
  await ready(page);
  await inPlace(page, "mine");
  const hour = (await mine(page)).hour;
  await page.waitForTimeout(1500);
  expect((await mine(page)).hour).toBe(hour);
  await button(page, "Continue: day 2").click();
  await expect(welcome(page)).toBeHidden();
  expect((await mine(page)).day).toBe(2);
  await expect.poll(async () => (await mine(page)).hour).not.toBe(hour);
});

test("starting again warns first, and Back keeps the garden", async ({ page }) => {
  await visit(page);
  await play(page, /^Empty bed/);
  await button(page, "Home").click();
  await button(page, "Start a new garden").click();
  await expect(welcome(page)).toContainText("This replaces the garden you have");
  await button(page, "Back").click();
  await button(page, "Continue: day 1").click();
  expect(Object.keys((await mine(page)).plants)).toHaveLength(0);
});

test("Escape closes the welcome without stopping the robot", async ({ page }) => {
  await visit(page);
  await page.keyboard.press("Escape");
  await expect(welcome(page)).toBeHidden();
  expect((await state(page)).stopped).toBe(false);
});

test("if nothing loads, the welcome says so", async ({ page }) => {
  await page.route("**/gen/brain.zip", (route) => route.abort());
  await page.goto("/");
  await expect(welcome(page)).toContainText("didn't load", { timeout: 60_000 });
});

test("saying yes while My garden is already opening still does the job", async ({ page }) => {
  await stubAI(page, { "sow two basil": job("sow_seeds", "two basil") });
  let go = () => {};
  const held = new Promise<void>((resolve) => (go = resolve));
  await page.route("**/gen/parts.json", async (route) => (await held, route.continue()));
  await visit(page);
  await button(page, "Look around").click();
  await say(page, "sow two basil");
  await expect(page.getByRole("log")).toContainText("Shall I open it");
  await button(page, "My garden").click();
  await button(page, "Yes").click();
  go();
  await expect.poll(async () => (await mine(page)) && Object.keys((await mine(page)).plants).length, { timeout: 75_000 }).toBe(14);
});

for (const size of [{ width: 390, height: 844 }, { width: 375, height: 667 }, { width: 1366, height: 700 }])
  test(`both ways in fit on a ${size.width} by ${size.height} screen`, async ({ page }) => {
    await page.setViewportSize(size);
    await page.goto("/");
    for (const name of ["Play", "Look around"]) await expect(button(page, name)).toBeInViewport({ ratio: 1 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  });
