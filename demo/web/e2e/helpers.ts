import { type Page, expect } from "@playwright/test";
import { readFileSync } from "node:fs";

type Example = { text: string; reply: string };
export const recorded: { model: string; examples: Example[]; garden: Example[] } = JSON.parse(
  readFileSync(new URL("../public/examples.json", import.meta.url), "utf8"),
);
const plain = (text: string) => text.toLowerCase().replace(/[^a-z ]/g, "");
const replies = new Map([...recorded.examples, ...recorded.garden].map((e) => [plain(e.text), e.reply]));

/** One of the AI's replies: a job and what it is for. */
export const job = (action: string, target: string | null = null, response = "Right away.", question: string | null = null) =>
  JSON.stringify({ intents: [{ action, target, question, response }] });

/** Stand in for the Worker. Anything it has no reply for gets a polite no. */
export async function stubAI(page: Page, more: Record<string, string> = {}) {
  const extra = new Map(Object.entries(more).map(([text, reply]) => [plain(text), reply]));
  await page.route("**/api/classify", async (route) => {
    const { text } = route.request().postDataJSON();
    const reply = extra.get(plain(text)) ?? replies.get(plain(text)) ??
      JSON.stringify({ intents: [{ action: "general_question", target: null, question: null, response: "Pardon?" }] });
    await route.fulfill({ json: { text: reply, model: "stub" } });
  });
}

/** Stand in for the gardening helper. Returns what it was asked. */
export async function stubHelper(page: Page, answers: string[]) {
  const asked: { text: string; before?: { question: string; answer: string } }[] = [];
  await page.route("**/api/answer", async (route) => {
    asked.push(route.request().postDataJSON());
    await route.fulfill({ json: { text: answers[Math.min(asked.length, answers.length) - 1] } });
  });
  return asked;
}

export async function open(page: Page) {
  await page.goto("/");
  await expect(page.locator("body")).toHaveAttribute("data-ready", "true", { timeout: 60_000 });
  await page.getByRole("button", { name: "Look around", exact: true }).click();
}

export async function say(page: Page, text: string) {
  await page.getByLabel("Type a command").fill(text);
  await page.keyboard.press("Enter");
}

export interface State {
  position: { x: number; y: number; z: number };
  moisture: Record<string, number>;
  running: boolean;
  stopped: boolean;
  tool: string | null;
  steps: { name: string; status: string }[];
  result: { status: string; say: string } | null;
}
export const state = (page: Page) => page.evaluate(() => (window as any).growmate.state()) as Promise<State>;

export async function finished(page: Page) {
  await expect.poll(async () => (await state(page)).result !== null, { timeout: 75_000 }).toBe(true);
  return (await state(page)).result!;
}

export const distance = (a: State["position"], b: State["position"]) =>
  Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z);
