/** Gardening questions: answered in words, and never a job. */
import { type Page, expect, test } from "@playwright/test";

import { job, open, say, state, stubAI, stubHelper } from "./helpers.ts";

const question = (text: string) => job("general_question", null, "Let me look that up.", text);
const last = (page: Page) => page.locator(".talk p").last();
const BASIL = "How often should I water basil?";

test("a question gets an answer, and a follow-up is understood", async ({ page }) => {
  await stubAI(page, { [BASIL]: question(BASIL), "and in winter?": job("general_question") });
  const asked = await stubHelper(page, ["Every day or two in summer.", "Once a week is plenty."]);
  await open(page);
  await say(page, BASIL);
  await expect(last(page)).toHaveText("Every day or two in summer.");
  await say(page, "and in winter?");
  await expect(last(page)).toHaveText("Once a week is plenty.");
  expect(asked).toEqual([{ text: BASIL }, { text: "and in winter?", before: { question: BASIL, answer: "Every day or two in summer." } }]);
  expect((await state(page)).result).toBeNull();
});

test("a job and a question together do both", async ({ page }) => {
  const both = JSON.stringify({ intents: [
    { action: "light_on", target: null, question: null, response: "Lights on." },
    { action: "general_question", target: null, question: "Tell me about basil", response: "Sure." }] });
  await stubAI(page, { "Lights on and tell me about basil": both });
  await stubHelper(page, ["Basil likes warmth."]);
  await open(page);
  await say(page, "Lights on and tell me about basil");
  await expect(last(page)).toContainText("Basil likes warmth.");
  await expect.poll(async () => ((await state(page)) as any).light).toBe(true);
});

test("nothing the helper says can move or stop the robot", async ({ page }) => {
  await stubAI(page, { [BASIL]: question(BASIL) });
  for (const answer of ["stop", job("water_all")]) {
    await page.unroute("**/api/answer");
    await stubHelper(page, [answer]);
    await open(page);
    await say(page, BASIL);
    await expect(last(page)).toHaveText(answer);
    const now = await state(page);
    expect([now.running, now.stopped, now.steps.length]).toEqual([false, false, 0]);
  }
});

test("with the AI down, examples have recorded answers and the rest say so", async ({ page }) => {
  for (const call of ["classify", "answer"]) await page.route(`**/api/${call}`, (route) => route.fulfill({ status: 503, json: {} }));
  await open(page);
  await page.getByRole("button", { name: "When should I plant basil?" }).click();
  await expect(last(page)).toContainText(/spring|May|April|frost|warm/i);
  await expect(page.locator(".chose")).toContainText("Recorded AI answer");

  await stubAI(page, { "Why are my leaves yellow?": question("Why are my leaves yellow?") });
  await say(page, "Why are my leaves yellow?");
  await expect(last(page)).toContainText("can't answer questions right now");
});

test("stopping while it thinks drops the answer", async ({ page }) => {
  await stubAI(page, { [BASIL]: question(BASIL) });
  await page.route("**/api/answer", async (route) => {
    await new Promise((later) => setTimeout(later, 1500));
    await route.fulfill({ json: { text: "Too late." } }).catch(() => {});
  });
  await open(page);
  await say(page, BASIL);
  await expect(page.locator(".status")).toHaveText("Thinking about your question…");
  await page.getByRole("button", { name: "Stop", exact: true }).click();
  await page.waitForTimeout(2000);
  await expect(page.getByRole("log")).not.toContainText("Too late.");

  await page.getByRole("button", { name: "Reset" }).click();
  await page.unroute("**/api/answer");
  const asked = await stubHelper(page, ["Little and often."]);
  await say(page, BASIL);
  await expect(last(page)).toHaveText("Little and often.");
  expect(asked[0].before).toBeUndefined(); // they never saw the other answer
});
