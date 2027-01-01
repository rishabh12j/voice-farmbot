import { type Page, expect, test } from "@playwright/test";

import { open, say, state, stubAI } from "./helpers.ts";

test.beforeEach(async ({ page }) => stubAI(page));

interface Spot {
  at: [number, number, number];
  facing: [number, number, number];
}
const camera = (page: Page) => page.evaluate(() => (window as any).growmate.camera()) as Promise<Spot>;
const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const gap = (a: number[], b: number[]) => Math.hypot(...a.map((v, i) => v - b[i]));
const dot = (a: number[], b: number[]) => a.reduce((sum, v, i) => sum + v * b[i], 0);
const moved = (from: Spot, to: Spot) => to.at.map((v, i) => v - from.at[i]);

/** Wait until the camera has stopped gliding. */
async function settled(page: Page): Promise<Spot> {
  let last = await camera(page);
  for (let i = 0; i < 40; i++) {
    await page.waitForTimeout(150);
    const now = await camera(page);
    if (gap(now.at, last.at) < 1e-4 && gap(now.facing, last.facing) < 1e-4) return now;
    last = now;
  }
  throw new Error("the camera never settled");
}
async function hold(page: Page, key: string, ms = 400) {
  const from = await settled(page);
  await page.keyboard.down(key);
  await page.waitForTimeout(ms);
  await page.keyboard.up(key);
  return moved(from, await settled(page));
}
async function drag(page: Page, dx: number, dy: number, which: "left" | "right" = "left") {
  const box = (await page.locator("canvas").boundingBox())!;
  const [x, y] = [box.x + box.width / 2, box.y + box.height / 2];
  await page.mouse.move(x, y);
  await page.mouse.down({ button: which });
  await page.mouse.move(x + dx, y + dy, { steps: 8 });
  await page.mouse.up({ button: which });
}

test("free roam: dragging looks around on the spot, and the keys walk", async ({ page }) => {
  await open(page);
  const start = await settled(page);
  await button(page, "Free roam").click();
  expect(gap((await settled(page)).at, start.at)).toBeLessThan(0.01); // begins where you were

  await drag(page, 200, 0);
  const turned = await settled(page);
  expect(gap(turned.at, start.at)).toBeLessThan(0.01);
  expect(gap(turned.facing, start.facing)).toBeGreaterThan(0.1);
  await drag(page, 0, -120);
  expect((await settled(page)).facing[2]).toBeLessThan(turned.facing[2] - 0.05); // dragging up looks down

  const { facing } = await settled(page);
  const ahead = [facing[0], facing[1], 0].map((v) => v / Math.hypot(facing[0], facing[1]));
  const right = [ahead[1], -ahead[0], 0];
  for (const [keys, way] of [
    [["ArrowUp", "w"], ahead],
    [["ArrowDown", "s"], ahead.map((v) => -v)],
    [["ArrowRight", "d"], right],
    [["ArrowLeft", "a"], right.map((v) => -v)],
    [["e"], [0, 0, 1]],
    [["q"], [0, 0, -1]],
  ] as [string[], number[]][])
    for (const key of keys) {
      const step = await hold(page, key, 150);
      expect(Math.hypot(...step), key).toBeGreaterThan(0.15);
      expect(dot(step, way) / Math.hypot(...step), key).toBeGreaterThan(0.99);
    }
});

test("free roam: scrolling goes to what you point at, and right-dragging slides", async ({ page }) => {
  await open(page);
  await button(page, "Free roam").click();
  const from = await settled(page);
  const box = (await page.locator("canvas").boundingBox())!;
  await page.mouse.move(box.x + box.width * 0.25, box.y + box.height / 2);
  for (let i = 0; i < 5; i++) await page.mouse.wheel(0, -100);
  const near = await settled(page);
  const step = moved(from, near);
  expect(dot(step, from.facing)).toBeGreaterThan(0.3);
  const right = [from.facing[1], -from.facing[0], 0];
  expect(dot(step, right)).toBeLessThan(-0.05); // the pointer was left of centre
  expect(gap(near.facing, from.facing)).toBeLessThan(0.001);

  await drag(page, 150, 0, "right");
  const slid = moved(near, await settled(page));
  expect(dot(slid, right)).toBeLessThan(-0.1); // the garden follows the hand
  expect(Math.abs(dot(slid, near.facing))).toBeLessThan(0.01);
});

test("free roam: you can't sink into the soil or lose the garden", async ({ page }) => {
  await open(page);
  await button(page, "Free roam").click();
  await settled(page);
  await hold(page, "q", 6000);
  expect((await camera(page)).at[2]).toBeGreaterThan(-0.475);
  for (let i = 0; i < 60; i++) await page.mouse.wheel(0, 400);
  const box = (await page.locator("canvas").boundingBox())!;
  await page.mouse.move(box.x + 200, box.y + 200);
  for (let i = 0; i < 60; i++) await page.mouse.wheel(0, 400);
  await hold(page, "e", 4000);
  const { at } = await settled(page);
  expect(gap(at, [2.75, 1.3, -0.5])).toBeLessThan(16);
  await button(page, "Whole bed").click();
  await page.waitForTimeout(1500);
  expect((await settled(page)).at[2]).toBeGreaterThan(2);
});

test("the on-screen arrows move you while they're held, and only show in free roam", async ({ page }) => {
  await open(page);
  await expect(button(page, "Forward")).toBeHidden();
  await button(page, "Free roam").click();
  for (const name of ["Forward", "Back", "Left", "Right", "Up", "Down"]) {
    const from = await settled(page);
    await button(page, name).hover();
    await page.mouse.down();
    await page.waitForTimeout(400);
    await page.mouse.up();
    const to = await settled(page);
    expect(gap(to.at, from.at), name).toBeGreaterThan(0.15);
    await page.waitForTimeout(300);
    expect(gap((await camera(page)).at, to.at), `${name} let go`).toBeLessThan(0.001);
  }
  const from = await settled(page);
  await button(page, "Forward").press("Enter"); // one step for people who don't use a pointer
  expect(gap((await settled(page)).at, from.at)).toBeGreaterThan(0.1);
  await button(page, "Whole bed").click();
  await expect(button(page, "Forward")).toBeHidden();
});

test("a walking key starts free roam from any view, but typing a command never moves you", async ({ page }) => {
  await open(page);
  const start = await settled(page);
  await page.getByLabel("Type a command").pressSequentially("we add seeds");
  await page.keyboard.press("ArrowLeft");
  expect(gap((await settled(page)).at, start.at)).toBeLessThan(0.001);
  await expect(button(page, "Free roam")).toHaveAttribute("aria-pressed", "false");

  await page.locator("canvas").click();
  const step = await hold(page, "w");
  expect(Math.hypot(...step)).toBeGreaterThan(0.15);
  await expect(button(page, "Free roam")).toHaveAttribute("aria-pressed", "true");
  await expect(button(page, "Whole bed")).toHaveAttribute("aria-pressed", "false");

  // The robot works on while you look elsewhere, and can be followed again.
  await say(page, "How is the basil doing?");
  await expect.poll(async () => (await state(page)).position.y, { timeout: 30_000 }).toBeGreaterThan(200);
  await button(page, "Follow robot").click();
  await page.waitForTimeout(1500);
  const { at } = await camera(page);
  const head = (await state(page)).position;
  expect(gap(at, [head.x / 1000, head.y / 1000, 0])).toBeLessThan(3);
});

test("in the whole-bed view, scrolling zooms in on what you point at", async ({ page }) => {
  await open(page);
  const from = await settled(page);
  const box = (await page.locator("canvas").boundingBox())!;
  await page.mouse.move(box.x + box.width * 0.25, box.y + box.height / 2);
  for (let i = 0; i < 6; i++) await page.mouse.wheel(0, -100);
  const step = moved(from, await settled(page));
  expect(dot(step, [from.facing[1], -from.facing[0], 0])).toBeLessThan(-0.1);
});

test.describe("on a phone", () => {
  test.use({ hasTouch: true, viewport: { width: 360, height: 640 } });
  test("one finger looks, two fingers move, and every button fits", async ({ page }) => {
    await open(page);
    await button(page, "Free roam").tap();
    for (const name of ["Free roam", "Whole bed", "Follow robot", "Forward", "Back", "Left", "Right", "Up", "Down", "Stop", "Speak"])
      await expect(button(page, name)).toBeInViewport({ ratio: 1 });
    const [garden, views, pad] = await Promise.all(["canvas", ".view-controls", ".pad"].map((s) => page.locator(s).boundingBox()));
    expect(pad!.y + pad!.height).toBeLessThanOrEqual(views!.y);
    expect(views!.y + views!.height).toBeLessThanOrEqual(garden!.y + garden!.height);
    expect(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)).toBe(false);

    const cdp = await page.context().newCDPSession(page);
    const touch = (type: string, ...points: [number, number][]) =>
      cdp.send("Input.dispatchTouchEvent", { type: type as any, touchPoints: points.map(([x, y], id) => ({ x, y, id })) });
    const from = await settled(page);
    await touch("touchStart", [60, 60]);
    for (let i = 1; i <= 6; i++) await touch("touchMove", [60 + i * 12, 60]);
    await touch("touchEnd");
    const looked = await settled(page);
    expect(gap(looked.at, from.at)).toBeLessThan(0.01);
    expect(gap(looked.facing, from.facing)).toBeGreaterThan(0.05);

    await touch("touchStart", [70, 80], [110, 80]);
    for (let i = 1; i <= 6; i++) await touch("touchMove", [70 - i * 8, 80], [110 + i * 8, 80]);
    await touch("touchEnd");
    const closer = await settled(page);
    expect(dot(moved(looked, closer), looked.facing)).toBeGreaterThan(0.2); // spreading goes closer
    expect(gap(closer.facing, looked.facing)).toBeLessThan(0.001);

    await touch("touchStart", [60, 40], [100, 40]);
    for (let i = 1; i <= 6; i++) await touch("touchMove", [60 + i * 10, 40], [100 + i * 10, 40]);
    await touch("touchEnd");
    const slid = moved(closer, await settled(page));
    expect(dot(slid, [closer.facing[1], -closer.facing[0], 0])).toBeLessThan(-0.1);
  });
});

test("Demo and Real speed, and 1× and 4×, change how fast the robot goes", async ({ page }) => {
  await open(page);
  const pace = async () => {
    const a = (await state(page)).position;
    await page.waitForTimeout(1000);
    const b = (await state(page)).position;
    return Math.hypot(a.x - b.x, a.y - b.y);
  };
  await button(page, "Real speed").click();
  await say(page, "How is the basil doing?");
  await expect.poll(async () => (await state(page)).position.y, { timeout: 30_000 }).toBeGreaterThan(60);
  const real = await pace();
  await button(page, "4×").click();
  const fast = await pace();
  expect(real).toBeGreaterThan(20);
  expect(real).toBeLessThan(120);
  expect(fast / real).toBeGreaterThan(2);
  await button(page, "1×").click();
  await button(page, "Demo speed").click();
  await expect.poll(pace, { timeout: 5_000 }).toBeGreaterThan(200); // at once, not from the next move
});
