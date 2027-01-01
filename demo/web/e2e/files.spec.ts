import { type Page, expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";

import { open, state, stubAI } from "./helpers.ts";

test.beforeEach(async ({ page }) => stubAI(page));

const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const garden = (page: Page) => page.getByRole("region", { name: "My garden" });
const mine = async (page: Page) => ((await state(page)) as any).my as { day: number; plants: Record<string, { growth: number }> };
const saved = (page: Page) => page.evaluate(() => (window as any).growmate.save()) as Promise<string>;

async function build(page: Page) {
  await open(page);
  await button(page, "My garden").click();
  await expect(page.locator("body")).toHaveAttribute("data-place", "mine", { timeout: 30_000 });
  await button(page, "Next morning").click();
  await button(page, "Change the garden").click();
}

test("a garden can be saved to a file and opened again", async ({ page }) => {
  await build(page);
  const before = await saved(page);
  const [download] = await Promise.all([page.waitForEvent("download"), button(page, "Save to a file").click()]);
  expect(download.suggestedFilename()).toBe("my-garden-day-2.json");
  const file = await download.path();
  expect(readFileSync(file, "utf8")).toBe(before);

  await button(page, "Empty bed").click();
  await button(page, "Start again").click();
  await expect.poll(async () => Object.keys((await mine(page)).plants).length, { timeout: 30_000 }).toBe(0);
  const [chooser] = await Promise.all([page.waitForEvent("filechooser"), button(page, "Open a file").click()]);
  await chooser.setFiles({ name: "my-garden-day-2.json", mimeType: "application/json", buffer: readFileSync(file) });
  await expect(page.getByText("my-garden-day-2.json holds a garden. Opening it replaces the garden you have.")).toBeVisible();
  await button(page, "Open it").click();
  await expect.poll(async () => Object.keys((await mine(page)).plants).length, { timeout: 30_000 }).toBe(12);
  expect((await mine(page)).day).toBe(2);
});

test("a file that isn't a garden says so, and nothing changes", async ({ page }) => {
  await build(page);
  const before = await saved(page);
  for (const [name, text] of [["photo.json", "\u0000\u0001"], ["other.json", '{"v":1}'], ["huge.json", " ".repeat(70_000)]]) {
    const [chooser] = await Promise.all([page.waitForEvent("filechooser"), button(page, "Open a file").click()]);
    await chooser.setFiles({ name, mimeType: "application/json", buffer: Buffer.from(text) });
    await expect(garden(page)).toContainText("That garden couldn't be read.");
    await expect(page.getByRole("region", { name: "A shared garden" })).toBeHidden();
    await button(page, "Save to a file").click();
    await expect(garden(page)).toContainText("Saved with your downloads.");
  }
  expect(await saved(page)).toBe(before);
});
