import { type Browser, type Page, expect, test } from "@playwright/test";

import { open, say, state, stubAI } from "./helpers.ts";

test.beforeEach(async ({ page }) => stubAI(page));

interface Plant { kind: string; x: number; y: number; growth: number }
const hook = <T>(page: Page, name: string, ...args: unknown[]) =>
  page.evaluate(([n, a]) => (window as any).growmate[n as string](...(a as unknown[])), [name, args] as const) as Promise<T>;
const mine = async (page: Page) => ((await state(page)) as any).my as { day: number; hour: number; plants: Record<string, Plant>; can_undo: boolean; settings: Record<string, unknown> };
const plants = async (page: Page) => Object.values((await mine(page)).plants);
const button = (page: Page, name: string | RegExp) => page.getByRole("button", { name, exact: true });
const garden = (page: Page) => page.getByRole("region", { name: "My garden" });
const hint = (page: Page) => page.locator(".hint");
/** Where a spot on the soil (mm) is on the page. */
const soil = (page: Page, x: number, y: number) => hook<{ x: number; y: number }>(page, "soil", x, y);

async function openMine(page: Page) {
  await open(page);
  await button(page, "My garden").click();
  await expect(page.locator("body")).toHaveAttribute("data-place", "mine", { timeout: 30_000 });
}
async function build(page: Page) {
  await openMine(page);
  await button(page, "Change the garden").click();
}
async function clickSoil(page: Page, x: number, y: number) {
  const at = await soil(page, x, y);
  await page.mouse.click(at.x, at.y);
}
async function drag(page: Page, from: { x: number; y: number }, to: { x: number; y: number }) {
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move((from.x + to.x) / 2, (from.y + to.y) / 2, { steps: 4 });
  await page.mouse.move(to.x, to.y, { steps: 4 });
  await page.mouse.up();
}
async function cameraMoved(page: Page, from: number[]) {
  const { at } = await hook<{ at: number[] }>(page, "camera");
  return Math.hypot(...at.map((v, i) => v - from[i])) > 0.01;
}
const near = (p: Plant, x: number, y: number) => Math.hypot(p.x - x, p.y - y) < 25; // a pixel is a few mm

test("click the soil to plant, as many as you like", async ({ page }) => {
  await build(page);
  await button(page, "Marigold").click();
  await expect(hint(page)).toContainText("Click the soil to plant a marigold");
  await clickSoil(page, 2400, 620);
  await expect.poll(async () => (await plants(page)).length).toBe(13);
  await clickSoil(page, 2400, 900);
  await expect.poll(async () => (await plants(page)).length).toBe(14);
  const added = (await plants(page)).filter((p) => p.kind === "Marigold");
  expect(near(added[0], 2400, 620) && near(added[1], 2400, 900)).toBe(true);
  const { drawn } = await hook<{ drawn: Record<string, number> }>(page, "garden");
  expect(drawn.Marigold).toBe(2);
});

test("a spot too close to another plant says why, and plants nothing", async ({ page }) => {
  await build(page);
  await button(page, "Basil").click();
  await clickSoil(page, 650, 300); // 150 mm from a lettuce
  await expect(hint(page)).toContainText("too close to the lettuce");
  await clickSoil(page, 60, 800);
  await expect(hint(page)).toContainText("further in from the edge");
  expect(await plants(page)).toHaveLength(12);
});

test("the marker shows a bad spot before you click", async ({ page }) => {
  await build(page);
  await button(page, "Basil").click();
  const [bad, good] = [await soil(page, 620, 300), await soil(page, 2400, 620)];
  await page.mouse.move(bad.x, bad.y);
  await expect(hint(page)).toContainText("too close to the lettuce");
  await page.mouse.move(good.x, good.y);
  await expect(hint(page)).toContainText("Click the soil");
});

test.describe("with a finger", () => {
  test.use({ hasTouch: true, viewport: { width: 390, height: 844 } });
  test("tap to plant", async ({ page }) => {
    await build(page);
    await expect(page.locator("canvas")).toBeInViewport({ ratio: 0.9 });
    for (const kind of ["Lettuce", "Tomato", "Marigold"]) await expect(button(page, kind)).toBeInViewport({ ratio: 0.9 });
    await button(page, "Marigold").tap();
    const at = await soil(page, 2400, 620);
    await page.touchscreen.tap(at.x, at.y);
    await expect.poll(async () => (await plants(page)).length).toBe(13);
    expect(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)).toBe(false);
  });
});

test("planting with the keyboard alone", async ({ page }) => {
  await build(page);
  await button(page, "Tomato").focus();
  await page.keyboard.press("Enter");
  const from = (await hook<{ at: number[] }>(page, "camera")).at;
  await page.keyboard.press("Enter"); // the middle of the bed: between the rows, or too close
  const before = (await plants(page)).length;
  for (let i = 0; i < 26; i++) await page.keyboard.press("ArrowRight");
  await expect(hint(page)).toContainText(/m along/);
  await page.keyboard.press("Enter");
  await expect.poll(async () => (await plants(page)).length).toBe(before + 1);
  expect(await cameraMoved(page, from)).toBe(false); // the arrows moved the marker, not the camera
  await page.keyboard.press("Escape");
  await expect(button(page, "Tomato")).toHaveAttribute("aria-pressed", "false");
  expect((await state(page)).stopped).toBe(false);
});

test("drag a plant to move it; a bad spot puts it back", async ({ page }) => {
  await build(page);
  const camera = (await hook<{ at: number[] }>(page, "camera")).at;
  await drag(page, await soil(page, 500, 300), await soil(page, 2400, 700));
  await expect.poll(async () => near((await mine(page)).plants[1], 2400, 700)).toBe(true);
  await drag(page, await soil(page, 1000, 300), await soil(page, 1500, 340));
  await expect(hint(page)).toContainText("too close to the lettuce");
  expect(near((await mine(page)).plants[2], 1000, 300)).toBe(true);
  expect(await cameraMoved(page, camera)).toBe(false); // the plant moved, not the view
});

test("dragging bare soil turns the view and plants nothing", async ({ page }) => {
  await build(page);
  await button(page, "Basil").click();
  const camera = (await hook<{ at: number[] }>(page, "camera")).at;
  const from = await soil(page, 2400, 620);
  await drag(page, from, { x: from.x - 150, y: from.y + 20 });
  await expect.poll(() => cameraMoved(page, camera)).toBe(true);
  expect(await plants(page)).toHaveLength(12);
});

test("move with the button, remove, and undo both", async ({ page }) => {
  await build(page);
  const card = page.getByRole("group", { name: "This plant" });
  const at = await hook<{ x: number; y: number }>(page, "spot", 1);
  await page.mouse.click(at.x, at.y);
  await card.getByRole("button", { name: "Move", exact: true }).click();
  await expect(hint(page)).toContainText("Click where the lettuce should go");
  await clickSoil(page, 2400, 700);
  await expect.poll(async () => near((await mine(page)).plants[1], 2400, 700)).toBe(true);
  const there = await hook<{ x: number; y: number }>(page, "spot", 1);
  await page.mouse.click(there.x, there.y);
  await card.getByRole("button", { name: "Remove" }).click();
  await expect.poll(async () => (await plants(page)).length).toBe(11);
  await expect(card).toBeHidden();
  await button(page, "Undo").click();
  await button(page, "Undo").click();
  expect(near((await mine(page)).plants[1], 500, 300)).toBe(true);
  await expect(button(page, "Undo")).toBeDisabled();
});

test("days stop while building, and the robot's work comes first", async ({ page }) => {
  await build(page);
  const at = (await mine(page)).hour;
  await page.waitForTimeout(1500);
  expect((await mine(page)).hour).toBe(at);
  await say(page, "How is the basil doing?"); // asking the robot ends building
  await expect(button(page, "Change the garden")).toBeVisible();
  await expect.poll(async () => (await state(page)).running).toBe(true);
  await button(page, "Change the garden").click();
  await button(page, "Marigold").click();
  await clickSoil(page, 2400, 620);
  await expect(hint(page)).toContainText("The robot is working");
  await page.keyboard.press("Escape"); // stopping always comes first
  await expect.poll(async () => (await state(page)).stopped).toBe(true);
  expect(await plants(page)).toHaveLength(12);
  await button(page, "Done").click();
  await expect.poll(async () => (await mine(page)).hour).toBeGreaterThan(at);
});

test("settings take effect", async ({ page }) => {
  await build(page);
  await garden(page).getByLabel("Soil").selectOption({ label: "Clay, dries slowly" });
  await garden(page).getByLabel("Weather").selectOption("Rainy");
  await garden(page).getByLabel("A day takes").selectOption("10 minutes");
  await garden(page).getByLabel("Plants grow").selectOption("Quickly");
  expect((await mine(page)).settings).toMatchObject({ soil: "clay", weather: "rainy", day_s: 600, grow: "quick" });
  await button(page, "Done").click();
  await expect(garden(page)).toContainText("Rainy today");
});

test("a bigger bed keeps every plant, and the robot reaches its far end", async ({ page }) => {
  test.slow();
  await build(page);
  await garden(page).getByLabel("Bed length").selectOption("4.5 m");
  await expect.poll(async () => (await mine(page)).settings.length, { timeout: 30_000 }).toBe(4.5);
  await garden(page).getByLabel("Bed width").selectOption("2 m");
  await expect.poll(async () => (await mine(page)).settings.width, { timeout: 30_000 }).toBe(2);
  expect(await plants(page)).toHaveLength(12);
  await button(page, "Marigold").click();
  await clickSoil(page, 4050, 1650);
  await expect.poll(async () => (await plants(page)).length).toBe(13);
  await say(page, "Water the dry marigolds"); // it goes to look, and isn't there for long
  await expect.poll(async () => (await state(page)).position.x, { timeout: 60_000, intervals: [100] }).toBeGreaterThan(4000);
  await expect.poll(async () => (await state(page)).result?.status, { timeout: 60_000 }).toBe("success");
});

test("a smaller bed asks before taking plants out", async ({ page }) => {
  test.slow();
  await build(page);
  await button(page, "Demo Greenhouse (56 plants)").click();
  await button(page, "Start again").click();
  await expect.poll(async () => (await plants(page)).length, { timeout: 30_000 }).toBe(56);
  const length = garden(page).getByLabel("Bed length");
  await length.selectOption("3 m");
  await expect(garden(page)).toContainText("These won't fit in a bed that size");
  await button(page, "Keep this size").click();
  await expect(length).toHaveValue("6");
  expect(await plants(page)).toHaveLength(56);
  await length.selectOption("3 m");
  await button(page, "Take them out").click();
  await expect.poll(async () => (await mine(page)).settings.length, { timeout: 30_000 }).toBe(3);
  const left = await plants(page);
  expect(left.length).toBeGreaterThan(5);
  expect(left.every((p) => p.x <= 2591.2)).toBe(true);
});

test("a plant moved out of the way isn't taken out with the others", async ({ page }) => {
  await build(page);
  await page.evaluate(() => {
    const growmate = (window as any).growmate;
    const garden = JSON.parse(growmate.save());
    garden.length = 3.5;
    garden.plants.push(["Tomato", 3000, 620]);
    garden.progress.growth.push(0.5);
    garden.progress.moisture.push(0.5);
    return growmate.load(JSON.stringify(garden));
  });
  await expect.poll(async () => (await plants(page)).length, { timeout: 30_000 }).toBe(13);
  await garden(page).getByLabel("Bed length").selectOption("3 m");
  await expect(garden(page)).toContainText("These won't fit in a bed that size: 1 tomato.");
  await drag(page, await soil(page, 3000, 620), await soil(page, 2400, 620));
  await expect.poll(async () => near((await plants(page))[12], 2400, 620)).toBe(true);
  await button(page, "Take them out").click();
  await expect.poll(async () => (await mine(page)).settings.length, { timeout: 30_000 }).toBe(3);
  expect(await plants(page)).toHaveLength(13);
});

test("with the keyboard, the bed ends up the size that was chosen", async ({ page }) => {
  await build(page);
  const length = garden(page).getByLabel("Bed length");
  await length.focus();
  for (const _ of [1, 2, 3]) await page.keyboard.press("ArrowDown"); // faster than a bed loads
  await expect(length).toHaveValue("4.5");
  await expect.poll(async () => (await mine(page)).settings.length, { timeout: 30_000 }).toBe(4.5);
  await page.waitForTimeout(2_000); // nothing else was waiting
  expect([(await mine(page)).settings.length, await length.inputValue()]).toEqual([4.5, "4.5"]);
  expect(await plants(page)).toHaveLength(12);
});

test("each ready-made garden, after asking", async ({ page }) => {
  test.slow();
  await build(page);
  for (const [name, count] of [["Demo Greenhouse (56 plants)", 56], ["Empty bed", 0], ["Salad bed", 12]] as const) {
    await button(page, name).click();
    await expect(garden(page)).toContainText("replaces your garden");
    await button(page, "Start again").click();
    await expect.poll(async () => (await plants(page)).length, { timeout: 30_000 }).toBe(count);
  }
  await button(page, "Empty bed").click();
  await button(page, "Keep mine").click();
  expect(await plants(page)).toHaveLength(12);
});

test("reloading keeps the garden and the day", async ({ page }) => {
  await build(page);
  await button(page, "Marigold").click();
  await clickSoil(page, 2400, 620);
  await expect.poll(async () => (await plants(page)).length).toBe(13);
  await button(page, "Done").click();
  await button(page, "Next morning").click();
  await expect(garden(page)).toContainText("Day 2");
  await page.reload();
  await expect(page.locator("body")).toHaveAttribute("data-place", "mine", { timeout: 60_000 }); // back where they were
  const now = await mine(page);
  expect([now.day, Object.keys(now.plants).length]).toEqual([2, 13]);
});

async function shareLink(page: Page): Promise<string> {
  await button(page, "Copy a link").click();
  const box = page.getByLabel("Link to this garden");
  await expect(box).toHaveValue(/#g=/);
  return box.inputValue();
}
/** Somebody else's browser. */
async function elsewhere(browser: Browser, url: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await stubAI(page);
  await page.goto(url);
  return page;
}

test("a link opens the same garden in another browser, from day 1", async ({ page, browser }) => {
  await build(page);
  await garden(page).getByLabel("Soil").selectOption("Sandy, dries fast");
  await button(page, "Pepper").click();
  await clickSoil(page, 2400, 620);
  await expect.poll(async () => (await plants(page)).length).toBe(13);
  const link = await shareLink(page);
  expect(link).toContain("#g=");
  expect(link.length).toBeLessThan(700);
  const requests: string[] = [];
  const friend = await elsewhere(browser, "about:blank");
  friend.on("request", (r) => requests.push(r.url()));
  await friend.goto(link);
  await expect(friend.locator("body")).toHaveAttribute("data-place", "mine", { timeout: 60_000 });
  const spots = (all: Plant[]) => all.map(({ kind, x, y }) => `${kind} ${x} ${y}`).sort();
  expect(spots(await plants(friend))).toEqual(spots(await plants(page)));
  const theirs = await mine(friend);
  expect([theirs.day, theirs.settings.soil]).toEqual([1, "sandy"]);
  expect(requests.filter((url) => url.includes("g="))).toEqual([]); // the garden never goes to the server
  expect(friend.url()).not.toContain("#g="); // so reloading keeps what they do next
  await friend.context().close();
});

test("a link asks before replacing a garden you have", async ({ page, browser }) => {
  await build(page);
  await button(page, "Marigold").click();
  await clickSoil(page, 2400, 620);
  await expect.poll(async () => (await plants(page)).length).toBe(13);
  const other = await elsewhere(browser, new URL("/", page.url()).href);
  await expect(other.locator("body")).toHaveAttribute("data-ready", "true", { timeout: 60_000 });
  await button(other, "Look around").click();
  await button(other, "My garden").click();
  await button(other, "Change the garden").click();
  const link = await shareLink(other);
  await other.context().close();

  for (const [answer, count] of [["Keep mine", 13], ["Open it", 12]] as const) {
    await page.goto("about:blank");
    await page.goto(link);
    await expect(page.getByText("Opening it replaces the garden you have")).toBeVisible({ timeout: 60_000 });
    await button(page, answer).click();
    await expect.poll(async () => (await mine(page)) && (await plants(page)).length, { timeout: 30_000 }).toBe(count);
  }
});

for (const [what, hash] of [["nonsense", "#g=hello"], ["a huge one", `#g=${"A".repeat(200_000)}`]] as const)
  test(`a broken link (${what}) says so and keeps the saved garden`, async ({ page }) => {
    await openMine(page);
    await button(page, "Next morning").click();
    await expect(garden(page)).toContainText("Day 2");
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto("about:blank");
    await page.goto(`/${hash}`);
    await expect(page.getByRole("log")).toContainText("That link doesn't have a garden", { timeout: 60_000 });
    await expect(page.locator("body")).toHaveAttribute("data-place", "mine", { timeout: 30_000 });
    expect((await mine(page)).day).toBe(2);
    expect(errors).toEqual([]);
  });

test("with storage blocked the game plays, and says it can't save", async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(window, "localStorage", { get: () => { throw new DOMException("no", "SecurityError"); } }));
  await openMine(page);
  await button(page, "Next morning").click();
  await expect(garden(page)).toContainText("Day 2");
  await expect(garden(page)).toContainText("can't save");
});

test("a damaged saved garden starts a new one, and says so", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("growmate.garden.v1", '{"v":1,"plants":"?"}'));
  await openMine(page);
  await expect(page.getByRole("log")).toContainText("couldn't read your saved garden");
  expect(await plants(page)).toHaveLength(12);
});
