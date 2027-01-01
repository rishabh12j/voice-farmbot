import { type Page, expect, test } from "@playwright/test";

import { distance, finished, open, say, state, stubAI } from "./helpers.ts";

const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const log = (page: Page) => page.getByRole("log");
const status = (page: Page) => page.getByRole("status");

/** Stand in for speech to text: each clip gets the next of these answers. */
async function hears(page: Page, ...answers: (string | number)[]) {
  const clips: Buffer[] = [];
  await page.route("**/api/transcribe", async (route) => {
    expect(route.request().headers()["content-type"]).toBe("audio/wav");
    clips.push(route.request().postDataBuffer()!);
    const answer = answers.shift() ?? "";
    await route.fulfill(typeof answer === "number" ? { status: answer, json: { error: "ai_unavailable" } } : { json: { text: answer } });
  });
  return clips;
}

/** Keep hold of the microphone the page opens, so a test can see if it was let go. */
const watchMic = (page: Page) =>
  page.addInitScript(() => {
    const real = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    const mics: MediaStream[] = ((window as any).mics = []);
    navigator.mediaDevices.getUserMedia = async (want) => {
      const stream = await real(want);
      mics.push(stream);
      return stream;
    };
  });
/** One entry for each time the microphone was opened: is it still on? */
const mics = (page: Page): Promise<boolean[]> =>
  page.evaluate(() => (window as any).mics.map((s: MediaStream) => s.getTracks().some((t) => t.readyState === "live")));

/** Replace the browser's voices, which differ from machine to machine. */
const fakeVoices = (page: Page) =>
  page.addInitScript(() => {
    const said: { text: string; voice: string }[] = ((window as any).said = []);
    const voices = [
      { name: "Online", lang: "en-US", localService: false, default: true },
      { name: "Deutsch", lang: "de-DE", localService: true, default: false },
      { name: "On this device", lang: "en-GB", localService: true, default: false },
    ];
    (window as any).SpeechSynthesisUtterance = class {
      volume = 1;
      voice: any;
      constructor(readonly text: string) {}
    };
    const synth = Object.assign(new EventTarget(), {
      getVoices: () => voices,
      speak: (u: any) => u.volume && said.push({ text: u.text, voice: u.voice?.name }),
      cancel: () => said.push({ text: "(hush)", voice: "" }),
    });
    Object.defineProperty(window, "speechSynthesis", { value: synth });
  });
const said = async (page: Page) =>
  ((await page.evaluate(() => (window as any).said)) as { text: string; voice: string }[]).filter((s) => s.text !== "(hush)");

async function startTalking(page: Page) {
  await button(page, "Speak").click();
  if (await button(page, "Okay").isVisible()) await button(page, "Okay").click();
  await expect(button(page, "Done")).toBeVisible();
}
async function talk(page: Page, ms = 700) {
  await startTalking(page);
  await page.waitForTimeout(ms);
  await button(page, "Done").click();
}

test.describe("with a microphone", () => {
  test.use({ permissions: ["microphone"] });
  test.beforeEach(async ({ page }) => {
    await stubAI(page);
    await watchMic(page);
  });

  test("'sow' heard as 'so' still sows", async ({ page }) => {
    await hears(page, "So three basil.", "So my basil is fine.");
    await open(page);
    for (const heard of ["Sow three basil.", "So my basil is fine."]) {
      await talk(page);
      await expect(log(page)).toContainText(heard);
    }
  });

  test("the first tap says where your voice goes, before the microphone opens", async ({ page }) => {
    await open(page);
    await button(page, "Speak").click();
    const notice = page.getByText("Your voice is sent to Cloudflare to turn it into text. This demo doesn't store it.");
    await expect(notice).toBeVisible();
    await button(page, "Not now").click();
    await expect(notice).toBeHidden();
    await expect(button(page, "Speak")).toBeVisible();
    expect(await mics(page)).toEqual([]);

    await button(page, "Speak").click();
    await button(page, "Okay").click();
    await expect(status(page)).toContainText("Listening");
    expect(await mics(page)).toEqual([true]);
    await button(page, "Done").click();
    await button(page, "Speak").click(); // told once is enough
    await expect(button(page, "Done")).toBeVisible();
  });

  test("a spoken command and a spoken yes water the marigolds", async ({ page }) => {
    const clips = await hears(page, "Water the marigolds.", "Yes, please.");
    await open(page);
    await talk(page, 1500);
    await expect(log(page)).toContainText("Water the marigolds.");
    await expect(page.getByText("Should I water all 6 marigolds?")).toBeVisible();
    expect(await mics(page)).toEqual([false]);

    // What was sent: 16 kHz mono WAV, as long as the talking, with sound in it.
    const [wav] = clips;
    expect(wav.toString("latin1", 0, 4) + wav.toString("latin1", 8, 12)).toBe("RIFFWAVE");
    expect([wav.readUInt16LE(20), wav.readUInt16LE(22), wav.readUInt32LE(24), wav.readUInt16LE(34)]).toEqual([1, 1, 16000, 16]);
    expect(wav.readUInt32LE(40)).toBe(wav.length - 44);
    const seconds = (wav.length - 44) / 32000;
    expect(seconds).toBeGreaterThan(1);
    expect(seconds).toBeLessThan(3);
    let loudest = 0;
    for (let i = 44; i < wav.length; i += 2) loudest = Math.max(loudest, Math.abs(wav.readInt16LE(i)));
    expect(loudest).toBeGreaterThan(1000);

    await talk(page);
    await expect.poll(async () => (await state(page)).running).toBe(true);
    await expect(log(page)).toContainText("Yes, please.");
  });

  test("listening ends by itself after ten seconds", async ({ page }) => {
    const clips = await hears(page, "Turn on the lights");
    await open(page);
    await startTalking(page);
    await page.waitForTimeout(8500);
    await expect(button(page, "Done")).toBeVisible();
    await expect(log(page)).toContainText("Lights on!");
    const seconds = (clips[0].length - 44) / 32000;
    expect(seconds).toBeGreaterThan(9);
    expect(seconds).toBeLessThan(10.6);
    expect(await mics(page)).toEqual([false]);
  });

  test("a spoken stop halts the robot, however much was said around it", async ({ page }) => {
    await hears(page, `${"Well I was thinking about the garden and ".repeat(8)} please stop now`);
    await open(page);
    await say(page, "How is the basil doing?");
    await expect.poll(async () => (await state(page)).position.y, { timeout: 30_000 }).toBeGreaterThan(200);
    await talk(page);
    await expect.poll(async () => (await state(page)).stopped).toBe(true);
    const at = await state(page);
    await page.waitForTimeout(1000);
    expect(distance((await state(page)).position, at.position)).toBeLessThan(50);
  });

  test("the Stop button while listening stops the robot and drops the recording", async ({ page }) => {
    const clips = await hears(page, "Water the marigolds");
    await open(page);
    await startTalking(page);
    await button(page, "Stop").click();
    expect((await state(page)).stopped).toBe(true);
    expect(await mics(page)).toEqual([false]);
    await expect(button(page, "Speak")).toBeVisible();
    await page.waitForTimeout(1000);
    expect(clips).toHaveLength(0);
  });

  test("the Stop button while a clip is being understood drops the command", async ({ page }) => {
    let answer = () => {};
    await page.route("**/api/transcribe", async (route) => {
      await new Promise<void>((resolve) => (answer = resolve));
      await route.fulfill({ json: { text: "How is the basil doing?" } });
    });
    await open(page);
    await talk(page);
    await expect(status(page)).toContainText("Working out what you said");
    await button(page, "Stop").click();
    await button(page, "Reset").click();
    answer();
    await page.waitForTimeout(1000);
    const now = await state(page);
    expect(now.running || now.steps.length > 0).toBe(false);
  });

  test("cancelling while the browser asks for permission leaves the microphone off", async ({ page }) => {
    const clips = await hears(page, "Water the marigolds");
    await page.addInitScript(() => {
      const open = navigator.mediaDevices.getUserMedia;
      navigator.mediaDevices.getUserMedia = async (want) => {
        await new Promise<void>((allow) => ((window as any).allow = allow));
        return open(want);
      };
    });
    await open(page);
    await button(page, "Speak").click();
    await button(page, "Okay").click();
    await expect(status(page)).toContainText("Your browser may ask to use the microphone");
    await button(page, "Cancel").click();
    await page.evaluate(() => (window as any).allow());
    await expect.poll(async () => (await mics(page)).length).toBe(1);
    await page.waitForTimeout(300);
    expect(await mics(page)).toEqual([false]);
    await expect(button(page, "Speak")).toBeVisible();
    expect(clips).toHaveLength(0);
  });

  test("leaving the tab turns the microphone off and sends nothing", async ({ page }) => {
    const clips = await hears(page, "Water the marigolds");
    await open(page);
    await startTalking(page);
    await page.evaluate(() => {
      Object.defineProperty(document, "hidden", { value: true, configurable: true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(await mics(page)).toEqual([false]);
    await page.waitForTimeout(500);
    expect(clips).toHaveLength(0);
  });

  test("when speech to text fails, it says so, and points to Stop if the robot is moving", async ({ page }) => {
    await hears(page, 503, "", 429, 503, "x ".repeat(150));
    await open(page);
    await talk(page);
    await expect(log(page)).toContainText("I can't turn speech into text right now");
    await talk(page);
    await expect(log(page)).toContainText("I didn't catch that");
    await talk(page);
    await expect(log(page)).toContainText("Give it a minute");
    await say(page, "How is the basil doing?");
    await expect.poll(async () => (await state(page)).running).toBe(true);
    await talk(page);
    await expect(log(page)).toContainText("To stop the robot, press the red Stop button");
    expect((await state(page)).running).toBe(true);
    await button(page, "Stop").click();
    await button(page, "Reset").click();
    await talk(page);
    await expect(log(page)).toContainText("That was a lot at once");
  });

  test("a spoken example still works from its recorded answer when only the classifier is down", async ({ page }) => {
    await page.route("**/api/classify", (route) => route.fulfill({ status: 503, json: { error: "ai_unavailable" } }));
    await hears(page, "My knees hurt. Please water the spearmint.");
    await open(page);
    await talk(page);
    await expect(page.getByText("Recorded AI answer")).toContainText("water: spearmint");
    await expect.poll(async () => (await state(page)).running).toBe(true);
  });

  test("a silent microphone is noticed without asking the AI", async ({ page }) => {
    const clips = await hears(page, "Thank you.");
    await page.addInitScript(() => {
      navigator.mediaDevices.getUserMedia = async () => new AudioContext().createMediaStreamDestination().stream;
    });
    await open(page);
    await talk(page);
    await expect(log(page)).toContainText("I didn't hear anything");
    expect(clips).toHaveLength(0);
  });

  test("replies are read aloud once you talk, by a voice on this device", async ({ page }) => {
    await hears(page, "Water the begonias", "Turn on the lights");
    await fakeVoices(page);
    await open(page);
    const aloud = button(page, "Read replies aloud");
    await expect(aloud).toHaveAttribute("aria-pressed", "false");
    await say(page, "Turn on the lights");
    await expect(log(page)).toContainText("Lights on!");
    expect(await said(page)).toEqual([]);

    await talk(page);
    await expect(log(page)).toContainText("I don't see any begonias");
    await expect(aloud).toHaveAttribute("aria-pressed", "true");
    const heard = await said(page);
    expect(heard.map((s) => s.text).join(" ")).toContain("I don't see any begonias");
    expect(new Set(heard.map((s) => s.voice))).toEqual(new Set(["On this device"]));

    // Turned off stays off, even after talking again.
    await aloud.click();
    await expect(aloud).toHaveAttribute("aria-pressed", "false");
    const before = (await said(page)).length;
    await talk(page);
    await expect(log(page).getByText("Lights on!")).toHaveCount(2);
    expect(await said(page)).toHaveLength(before);
  });

  test("the robot keeps quiet while it listens", async ({ page }) => {
    await hears(page, "Turn on the lights");
    await fakeVoices(page);
    await open(page);
    await button(page, "Read replies aloud").click();
    await say(page, "How is the basil doing?");
    await expect.poll(async () => (await state(page)).running).toBe(true);
    await startTalking(page);
    const all = await page.evaluate(() => (window as any).said);
    expect(all.at(-1).text).toBe("(hush)");
    await page.getByRole("button", { name: "4×" }).click();
    await finished(page);
    await expect(button(page, "Done")).toBeVisible(); // still listening when the job ended
    expect((await page.evaluate(() => (window as any).said)).length).toBe(all.length);
  });

  test("on a phone, Speak, Stop and the notice fit on the screen", async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 640 });
    await open(page);
    await button(page, "Speak").click();
    for (const name of ["Speak", "Stop", "Okay", "Not now"]) await expect(button(page, name)).toBeInViewport({ ratio: 1 });
    await button(page, "Okay").click();
    for (const name of ["Done", "Stop"]) {
      const box = (await button(page, name).boundingBox())!;
      expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(44);
    }
    await button(page, "Stop").click();
    for (const name of ["Speak", "Stop", "Reset"]) {
      await expect(button(page, name)).toBeInViewport({ ratio: 1 });
      // The words need some room to either side.
      const spare = await button(page, name).evaluate((b) => {
        const words = document.createRange();
        words.selectNodeContents(b);
        return b.clientWidth - words.getBoundingClientRect().width;
      });
      expect(spare, name).toBeGreaterThan(20);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)).toBe(false);
  });
});

test("on a small phone, a question comes with its Yes and No in view", async ({ page }) => {
  await stubAI(page);
  await page.setViewportSize({ width: 360, height: 640 });
  await open(page);
  await say(page, "Water the marigolds");
  await expect(page.getByText("Should I water all 6 marigolds?")).toBeInViewport({ ratio: 0.9 });
  for (const name of ["Yes", "No", "Speak", "Stop"]) await expect(button(page, name)).toBeInViewport({ ratio: 1 });
});

test("with the microphone refused, it says what to do, and typing still works", async ({ page }) => {
  await stubAI(page);
  await open(page);
  await button(page, "Speak").click();
  await button(page, "Okay").click();
  await expect(log(page)).toContainText("isn't allowed to use the microphone");
  await expect(button(page, "Speak")).toBeVisible();
  await say(page, "Turn on the lights");
  await expect(log(page)).toContainText("Lights on!");
});

test("with no microphone, or a browser that can't record, it says so", async ({ page }) => {
  await stubAI(page);
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = async () => {
      throw new DOMException("none", "NotFoundError");
    };
  });
  await open(page);
  await button(page, "Speak").click();
  await button(page, "Okay").click();
  await expect(log(page)).toContainText("I can't find a microphone");
  await page.evaluate(() => Object.defineProperty(navigator, "mediaDevices", { value: undefined }));
  await button(page, "Speak").click();
  await expect(log(page)).toContainText("This browser can't record sound here");
});

test("\"yes, but…\" is a new request, not a yes", async ({ page }) => {
  await stubAI(page);
  await open(page);
  for (const text of ["Yes, but only the dry ones", "Okay, now check the tomatoes", "Thank you."]) {
    await say(page, "Water the marigolds");
    await expect(button(page, "Yes")).toBeVisible();
    await say(page, text);
    await expect(button(page, "Yes")).toBeHidden();
    await expect(log(page)).toContainText("Pardon?");
    expect((await state(page)).running, text).toBe(false);
  }
  await say(page, "Water the marigolds");
  await expect(button(page, "Yes")).toBeVisible();
  await say(page, "Yes, go ahead, please!");
  await expect.poll(async () => (await state(page)).running).toBe(true);
});
