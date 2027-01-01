import { type Page, expect, test } from "@playwright/test";

import { finished, open, recorded, say, state, stubAI } from "./helpers.ts";

test.beforeEach(async ({ page }) => stubAI(page));

interface Plant { kind: string; label: string; growth: number; ready: boolean; dry: boolean; droop: number }
interface Mine {
  day: number;
  hour: number;
  paused: boolean;
  plants: Record<string, Plant>;
  tally: { harvest: Record<string, number>; waterings: number };
}
const hook = <T>(page: Page, name: string, ...args: unknown[]) =>
  page.evaluate(([n, a]) => (window as any).growmate[n as string](...(a as unknown[])), [name, args] as const) as Promise<T>;
const mine = async (page: Page) => ((await state(page)) as any).my as Mine;
const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const garden = (page: Page) => page.getByRole("region", { name: "My garden" });

async function enter(page: Page, place: "My garden" | "Demo Greenhouse") {
  await button(page, place).click();
  await expect(page.locator("body")).toHaveAttribute("data-place", place === "My garden" ? "mine" : "maynooth", { timeout: 30_000 });
}
async function openMine(page: Page) {
  await open(page);
  await enter(page, "My garden");
}
/** Carry on from my garden with something about it changed. */
async function change(page: Page, edit: (saved: any) => void) {
  const saved = JSON.parse(await hook<string>(page, "save"));
  edit(saved);
  await hook(page, "load", JSON.stringify(saved));
}

test("My garden opens with the salad bed, drawn with the right plants", async ({ page }) => {
  await openMine(page);
  const plants = Object.values((await mine(page)).plants);
  expect(plants).toHaveLength(12);
  const { drawn } = await hook<{ drawn: Record<string, number> }>(page, "garden");
  expect(drawn).toEqual({ Lettuce_little_gem: 4, Basil: 3, Scallion: 3, Tomato: 2, Nettle: 2 });
  await expect(garden(page)).toContainText("Day 1");
  await expect(garden(page)).toContainText("Needs water");
  await expect(page.getByRole("group", { name: "Robot speed" })).toBeHidden(); // it could never keep up at real speed
});

test("'water the dry ones' leaves no plant needing water", async ({ page }) => {
  await openMine(page);
  await change(page, (saved) => (saved.weather = "mild")); // rain could get there before the robot
  const dry = Object.values((await mine(page)).plants).filter((p) => p.dry).length;
  expect(dry).toBeGreaterThan(0);
  await button(page, "4×").click();
  await page.getByRole("button", { name: "Water the dry ones" }).click();
  expect((await finished(page)).status).toBe("success");
  const after = await mine(page);
  expect(Object.values(after.plants).filter((p) => p.dry)).toEqual([]);
  expect(after.tally.waterings).toBe(dry);
  await expect(garden(page)).toContainText("Nothing right now");
});

test("the next morning comes when asked, but not while the robot works", async ({ page }) => {
  await openMine(page);
  await button(page, "Next morning").click();
  await expect(garden(page)).toContainText("Day 2");
  await say(page, "How is the basil doing?");
  await expect.poll(async () => (await state(page)).running).toBe(true);
  await button(page, "Next morning").click();
  await expect(garden(page)).toContainText("The robot is working");
  expect((await mine(page)).day).toBe(2);
});

test("pausing stops the days", async ({ page }) => {
  await openMine(page);
  await button(page, "Pause days").click();
  const at = (await mine(page)).hour;
  await page.waitForTimeout(1500);
  expect((await mine(page)).hour).toBe(at);
  await button(page, "Carry on").click();
  await expect.poll(async () => (await mine(page)).hour).toBeGreaterThan(at);
});

test("the morning routine runs by itself", async ({ page }) => {
  await openMine(page);
  await garden(page).getByLabel("Each morning").selectOption("Water the dry ones");
  await button(page, "Next morning").click();
  await expect.poll(async () => (await state(page)).running).toBe(true);
  await expect(page.getByRole("log")).toContainText("Good morning");
});

test("a full-grown plant can be clicked and picked", async ({ page }) => {
  await openMine(page);
  await change(page, (saved) => (saved.progress.growth[0] = 1));
  await expect(garden(page)).toContainText("Ready to pick");
  const at = await hook<{ x: number; y: number }>(page, "spot", 1);
  await page.mouse.click(at.x, at.y);
  const card = page.getByRole("group", { name: "This plant" });
  await expect(card).toContainText("Lettuce");
  await expect(card).toContainText("Full-grown");
  await card.getByRole("button", { name: "Close" }).click();
  const sign = await hook<{ x: number; y: number }>(page, "signSpot", 1);
  expect(at.y - sign.y).toBeGreaterThan(15);
  await page.mouse.click(sign.x, sign.y); // the tick above it will do too
  await card.getByRole("button", { name: "Pick it" }).click();
  await expect(card).toBeHidden();
  await expect(garden(page)).toContainText("1 lettuce");
  expect((await mine(page)).tally.harvest).toEqual({ lettuce: 1 });
  const { drawn } = await hook<{ drawn: Record<string, number> }>(page, "garden");
  expect(drawn.Lettuce_little_gem).toBe(3);
});

test("a young plant's card says how it's doing, and can't be picked", async ({ page }) => {
  await openMine(page);
  await change(page, (saved) => ((saved.progress.growth[5] = 0.4), (saved.progress.moisture[5] = 0.1)));
  const at = await hook<{ x: number; y: number }>(page, "spot", 6);
  await page.mouse.click(at.x, at.y);
  const card = page.getByRole("group", { name: "This plant" });
  await expect(card).toContainText("Basil");
  await expect(card).toContainText("needs water");
  await expect(card).toContainText("40%");
  await expect(card.getByRole("button", { name: "Pick it" })).toBeDisabled();
  await card.getByRole("button", { name: "Close" }).click();
  await expect(card).toBeHidden();
});

test("everything that's ready can be picked without the 3D view", async ({ page }) => {
  await openMine(page);
  await expect(button(page, "Pick them all")).toBeHidden();
  await change(page, (saved) => (saved.progress.growth = saved.progress.growth.map((_: number, i: number) => (i < 5 ? 1 : 0.2))));
  await button(page, "Pick them all").click();
  await expect(garden(page)).toContainText("4 lettuces, 1 basil");
  expect(Object.keys((await mine(page)).plants)).toHaveLength(7);
});

test("plants are drawn bigger as they grow, and droop when they're dry", async ({ page }) => {
  await openMine(page);
  const heights = async (growth: number, moisture: number) => {
    await change(page, (saved) => {
      saved.progress.growth.fill(growth);
      saved.progress.moisture.fill(moisture);
    });
    return (await hook<{ heights: Record<string, number> }>(page, "garden")).heights;
  };
  const [seedling, grown, dry] = [await heights(0, 0.9), await heights(1, 0.9), await heights(1, 0)];
  for (const index of Object.keys(grown)) {
    expect(seedling[index] / grown[index]).toBeCloseTo(0.25, 1);
    expect(dry[index] / grown[index]).toBeCloseTo(0.65, 1);
  }
});

test("signs stand over the plants that need something", async ({ page }) => {
  await openMine(page);
  await change(page, (saved) => {
    saved.progress.growth = saved.progress.growth.map((_: number, i: number) => (i < 2 ? 1 : 0.3));
    saved.progress.moisture = saved.progress.moisture.map((_: number, i: number) => (i % 4 === 0 ? 0.1 : 0.9));
    saved.progress.weeds = [];
  });
  const { signs } = await hook<{ signs: object }>(page, "garden");
  expect(signs).toEqual({ thirsty: [5, 9], ripe: [1, 2], weeds: [] }); // plant 1 is dry too, but picking comes first
  await enter(page, "Demo Greenhouse");
  expect((await hook<{ signs: object }>(page, "garden")).signs).toEqual({ thirsty: [], ripe: [], weeds: [] });
});

test("on a laptop, the robot's steps stay on screen while it works", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openMine(page);
  await page.getByRole("button", { name: "Water the dry ones" }).click();
  await expect.poll(async () => (await state(page)).steps.filter((s) => s.status === "success").length, { timeout: 30_000 }).toBeGreaterThan(8);
  await expect(page.getByRole("list", { name: "Robot steps" }).locator("[data-status=running]")).toBeInViewport({ ratio: 0.9 });
  await expect(button(page, "Pause days")).toBeInViewport({ ratio: 0.9 });
});

test("days wait while the tab is hidden", async ({ page }) => {
  await openMine(page);
  const hide = (hidden: boolean) =>
    page.evaluate((h) => {
      Object.defineProperty(document, "hidden", { value: h, configurable: true });
      document.dispatchEvent(new Event("visibilitychange"));
    }, hidden);
  await hide(true);
  await page.waitForTimeout(200);
  const at = (await mine(page)).hour;
  await page.waitForTimeout(5000);
  expect((await mine(page)).hour).toBe(at);
  await hide(false);
  await page.waitForTimeout(500);
  expect((await mine(page)).hour - at).toBeLessThan(0.5); // and doesn't catch up
});

test("going to the Demo Greenhouse and back keeps my garden, and it still works", async ({ page }) => {
  await openMine(page);
  await change(page, (saved) => (saved.progress.growth[0] = 1));
  await button(page, "Pick them all").click();
  await button(page, "Next morning").click();
  await enter(page, "Demo Greenhouse");
  await expect(garden(page)).toBeHidden();
  expect((await state(page) as any).my).toBeUndefined();
  const { drawn } = await hook<{ drawn: Record<string, number> }>(page, "garden");
  expect(Object.values(drawn).reduce((a, b) => a + b)).toBe(56);
  await button(page, "4×").click();
  await say(page, "My knees hurt, please water the spearmint");
  expect((await finished(page)).status).toBe("success");

  await enter(page, "My garden");
  const back = await mine(page);
  expect([back.day, Object.keys(back.plants).length, back.tally.harvest]).toEqual([2, 11, { lettuce: 1 }]);
  expect((await state(page)).result).toBeNull();
  await expect(page.getByText("The AI chose")).toBeHidden(); // that was in the other garden
});

test("leaving while the robot works and the AI thinks leaves nothing behind", async ({ page }) => {
  await openMine(page);
  await say(page, "How is the basil doing?");
  await expect.poll(async () => (await state(page)).running).toBe(true);
  await enter(page, "Demo Greenhouse");
  let answer = () => {};
  await page.route("**/api/classify", async (route) => {
    await new Promise<void>((go) => (answer = go));
    await route.fulfill({ json: { text: recorded.examples[2].reply, model: "stub" } });
  });
  await say(page, "check something slowly");
  await expect(page.getByRole("status").first()).toContainText("Working out");
  await enter(page, "My garden");
  answer();
  await page.waitForTimeout(700);
  const now = await state(page);
  expect([now.running, now.result]).toEqual([false, null]);
});

test("switching back and forth doesn't use up memory", async ({ page }) => {
  await openMine(page);
  type Memory = { mujoco: number; python: number; shapes: number; textures: number };
  const around = async (times: number) => {
    for (let i = 0; i < times; i++) {
      await enter(page, "Demo Greenhouse");
      await enter(page, "My garden");
    }
    await page.waitForTimeout(300);
    return hook<Memory>(page, "memory");
  };
  const before = await around(2);
  const after = await around(5);
  expect(after.mujoco).toBeGreaterThan(0);
  expect((after.mujoco + after.python - before.mujoco - before.python) / 1e6).toBeLessThan(50);
  expect([after.shapes, after.textures]).toEqual([before.shapes, before.textures]);
});

test("if My garden can't load, it says so and the Demo Greenhouse carries on", async ({ page }) => {
  await page.route("**/gen/parts.json", (route) => route.abort());
  await open(page);
  await button(page, "My garden").click();
  await expect(page.getByRole("log")).toContainText("My garden didn't load");
  await expect(button(page, "Demo Greenhouse")).toHaveAttribute("aria-pressed", "true");
  await say(page, "Turn on the lights");
  await expect(page.getByRole("log")).toContainText("Lights on!");
  await page.unroute("**/gen/parts.json");
  await enter(page, "My garden"); // trying again works
});

test("without 3D graphics my garden can still be played", async ({ page }) => {
  await page.addInitScript(() => {
    const real = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (this: HTMLCanvasElement, kind: string, ...rest: any[]) {
      return kind.startsWith("webgl") ? null : (real as any).call(this, kind, ...rest);
    } as any;
  });
  await openMine(page);
  await button(page, "Next morning").click();
  await expect(garden(page)).toContainText("Day 2");
});

test("on a phone, my garden, STOP and the picture all fit", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 780 });
  await openMine(page);
  for (const box of [button(page, "Stop"), page.locator("canvas"), garden(page).getByRole("heading", { name: "Day 1" })])
    await expect(box).toBeInViewport({ ratio: 0.9 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)).toBe(false);
  await say(page, "How is the basil doing?");
  await expect(page.getByRole("list", { name: "Robot steps" }).locator("[data-status=running]")).toBeInViewport({ timeout: 20_000 });
});
