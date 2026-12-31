import { expect, test } from "@playwright/test";

import { distance, finished, open, recorded, say, state, stubAI } from "./helpers.ts";

test("with the AI down, examples still work from recorded answers, and say so", async ({ page }) => {
  await page.route("**/api/*", (route) => route.fulfill({ status: 503, json: { error: "ai_unavailable" } }));
  await open(page);
  await say(page, "please water some plants for me");
  const log = page.getByRole("log");
  await expect(log).toContainText("The AI isn't available right now");
  await expect(log).toContainText("The examples still work");
  expect((await state(page)).running).toBe(false);

  await page.getByRole("button", { name: "4×" }).click();
  await page.getByRole("button", { name: "My knees hurt, please water the spearmint" }).click();
  await expect(page.getByText("Recorded AI answer")).toContainText(`water: spearmint (${recorded.model})`);
  expect((await finished(page)).status).toBe("success");
});

test("a recorded answer is still called recorded after saying yes", async ({ page }) => {
  await page.route("**/api/*", (route) => route.fulfill({ status: 503, json: { error: "ai_unavailable" } }));
  await open(page);
  await page.getByRole("button", { name: "Water the marigolds", exact: true }).click();
  await page.getByRole("button", { name: "Yes", exact: true }).click();
  await page.waitForFunction(() => (window as any).growmate.state().running);
  await expect(page.getByText(`(${recorded.model})`)).toContainText("Recorded AI answer: water: marigold");
});

test("too many requests has its own message", async ({ page }) => {
  await page.route("**/api/*", (route) => route.fulfill({ status: 429, json: { error: "too_fast" } }));
  await open(page);
  await say(page, "hello there");
  await expect(page.getByRole("log")).toContainText("Give it a minute");
});

test("STOP works with the network gone", async ({ page, context }) => {
  await stubAI(page);
  await open(page);
  await say(page, "How is the basil doing?");
  await expect.poll(async () => (await state(page)).position.y, { timeout: 30_000 }).toBeGreaterThan(200);
  await context.setOffline(true);
  await say(page, "stop!");
  await expect.poll(async () => (await state(page)).stopped).toBe(true);
  const at = await state(page);
  await page.waitForTimeout(1000);
  expect(distance((await state(page)).position, at.position)).toBeLessThan(50);
  await expect(page.getByRole("log")).toContainText("I stopped because you asked me to");
});

test("STOP while the AI is thinking cancels the command", async ({ page }) => {
  let answer = () => {};
  await page.route("**/api/classify", async (route) => {
    await new Promise<void>((resolve) => (answer = resolve));
    await route.fulfill({ json: { text: recorded.examples[2].reply, model: "stub" } });
  });
  await open(page);
  await say(page, "How is the basil doing?");
  await expect(page.getByRole("status")).toContainText("Working out what you mean");
  await page.getByRole("button", { name: "Stop" }).click();
  await page.getByRole("button", { name: "Reset" }).click();
  answer();
  await page.waitForTimeout(1000);
  const now = await state(page);
  expect(now.running || now.steps.length > 0).toBe(false);
});

test("without 3D graphics there is a message, and commands still work", async ({ page }) => {
  await stubAI(page);
  await page.addInitScript(() => {
    HTMLCanvasElement.prototype.getContext = () => null;
  });
  await open(page);
  await expect(page.getByText("3D graphics turned off")).toBeVisible();
  await say(page, "Turn on the lights");
  await expect(page.getByRole("log")).toContainText("Lights on!");
});

for (const file of ["brain.zip", "plants/plants.bin", "plants/leaves.webp"])
  test(`if the garden can't load (${file}), it says so`, async ({ page }) => {
    await page.route(`**/gen/${file}`, (route) => route.abort());
    await page.goto("/");
    await expect(page.getByRole("status")).toContainText("didn't load", { timeout: 60_000 });
  });
