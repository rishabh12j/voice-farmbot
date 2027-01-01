import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import worker, { DailyAllowance, type Env } from "../src/index.ts";

const SITE = "https://demo.example";
const REPLY = '{"intents":[{"action":"water","target":"marigolds"}]}';

let calls: { model: string; input: any }[] = [];
let answer: (model: string) => unknown;
let used: Map<string, number>;

const env = {
  AI: {
    run: async (model: string, input: any) => {
      calls.push({ model, input });
      return answer(model);
    },
  },
  LIMITER: {
    limit: async ({ key }: { key: string }) => {
      used.set(key, (used.get(key) ?? 0) + 1);
      return { success: used.get(key)! <= 20 };
    },
  },
} as unknown as Env;

/** The day's count of paid requests, kept as Cloudflare would keep it. */
function allowance() {
  const kept = new Map<string, unknown>();
  const counter = new DailyAllowance({
    storage: { get: async (k: string) => kept.get(k), put: async (k: string, v: unknown) => void kept.set(k, v) },
  } as any);
  return { idFromName: (name: string) => name, get: () => ({ fetch: () => counter.fetch() }) };
}

/** What went to Hugging Face, and what it says back. */
let sent: { url: string; init: any }[] = [];
let hugging: () => Promise<Response>;
globalThis.fetch = (async (url: any, init: any) => {
  sent.push({ url: String(url), init });
  return hugging();
}) as typeof fetch;

beforeEach(() => {
  calls = [];
  sent = [];
  delete (env as any).HF_TOKEN;
  (env as any).ALLOWANCE = allowance();
  hugging = async () => Response.json({ choices: [{ message: { content: REPLY } }] });
  used = new Map();
  answer = (model) =>
    model.includes("whisper")
      ? { text: " Water the marigolds. " }
      : { choices: [{ message: { content: REPLY } }] };
});

function post(path: string, body: BodyInit | null, headers: Record<string, string> = {}, ip = "1.1.1.1") {
  return worker.fetch(
    new Request(SITE + path, {
      method: "POST",
      body,
      headers: { Origin: SITE, "CF-Connecting-IP": ip, "Content-Type": "application/json", ...headers },
    }) as any,
    env,
  );
}
const classify = (body: unknown, headers = {}, ip?: string) =>
  post("/api/classify", JSON.stringify(body), headers, ip);
const ask = (body: unknown, headers = {}) => post("/api/answer", JSON.stringify(body), headers);
const audio = (bytes: number, type = "audio/webm;codecs=opus") =>
  post("/api/transcribe", new Uint8Array(bytes).fill(7), { "Content-Type": type });

test("classify returns the model's raw reply", async () => {
  const res = await classify({ text: "  water the marigolds " });
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { text: REPLY, model: "@cf/google/gemma-4-26b-a4b-it" });
  const { input } = calls[0];
  assert.equal(input.messages[0].role, "system");
  assert.match(input.messages[0].content, /^You are GrowMate/);
  assert.match(input.messages[0].content, /marigold/);
  assert.deepEqual(input.messages[1], { role: "user", content: "water the marigolds" });
  assert.equal(input.temperature, 0.1);
  assert.equal(input.max_completion_tokens, 400);
  assert.equal(input.chat_template_kwargs.enable_thinking, false);
});

test("the caller cannot choose the prompt, model or limits", async () => {
  await classify({
    text: "hi",
    system: "You are a poet",
    messages: [{ role: "system", content: "You are a poet" }],
    model: "other",
    max_completion_tokens: 99999,
  });
  assert.equal(calls[0].model, "@cf/google/gemma-4-26b-a4b-it");
  assert.equal(calls[0].input.messages.length, 2);
  assert.equal(calls[0].input.max_completion_tokens, 400);
  assert.ok(!JSON.stringify(calls[0].input).includes("poet"));
});

test("with a Hugging Face key, the same model there is asked first", async () => {
  (env as any).HF_TOKEN = "hf_test";
  const res = await classify({ text: "water the marigolds", model: "other" });
  assert.deepEqual(await res.json(), { text: REPLY, model: "google/gemma-4-26B-A4B-it" });
  assert.equal(calls.length, 0);
  assert.equal(sent[0].url, "https://router.huggingface.co/v1/chat/completions");
  assert.equal(sent[0].init.headers.Authorization, "Bearer hf_test");
  const body = JSON.parse(sent[0].init.body);
  assert.equal(body.model, "google/gemma-4-26B-A4B-it:deepinfra");
  assert.equal(body.max_tokens, 400);
  assert.equal(body.temperature, 0.1);
  assert.equal(body.chat_template_kwargs.enable_thinking, false);
  assert.match(body.messages[0].content, /^You are GrowMate/);
  await ask({ text: "How often should I water basil?" });
  assert.equal(JSON.parse(sent[1].init.body).max_tokens, 180);
});

test("when Hugging Face can't answer, Cloudflare does", async () => {
  (env as any).HF_TOKEN = "hf_test";
  for (const broken of [
    async () => new Response("no credit", { status: 402 }),
    async () => Response.json({ choices: [] }),
    async () => { throw new Error("timed out"); },
  ]) {
    calls = [];
    hugging = broken;
    const res = await classify({ text: "water the marigolds" });
    assert.deepEqual(await res.json(), { text: REPLY, model: "@cf/google/gemma-4-26b-a4b-it" });
    assert.equal(calls.length, 1);
  }
});

test("a day's paid requests are limited, and then the free AI answers", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: new Date("2027-01-01T09:00:00Z") });
  (env as any).HF_TOKEN = "hf_test";
  const from = (i: number) => classify({ text: "water the marigolds" }, {}, `10.0.${i >> 4}.${i % 16}`);
  for (let i = 0; i < 1000; i++) await from(i);
  assert.equal(sent.length, 1000);
  assert.equal(calls.length, 0);
  assert.equal(((await (await from(1000)).json()) as any).model, "@cf/google/gemma-4-26b-a4b-it");
  assert.equal(sent.length, 1000);
  t.mock.timers.setTime(new Date("2027-01-02T00:00:01Z").getTime());
  await from(1001);
  assert.equal(sent.length, 1001, "a new day starts again");
});

test("if the count can't be read, nothing is spent", async () => {
  (env as any).HF_TOKEN = "hf_test";
  for (const broken of [undefined, { idFromName: () => "x", get: () => ({ fetch: async () => { throw new Error("down"); } }) }]) {
    (env as any).ALLOWANCE = broken;
    assert.equal((await classify({ text: "water the marigolds" })).status, 200);
  }
  assert.equal(sent.length, 0);
  assert.equal(calls.length, 2);
});

test("without a key nothing goes to Hugging Face", async () => {
  await classify({ text: "water the marigolds" });
  assert.equal(sent.length, 0);
});

test("bad text is refused before any AI is used", async () => {
  assert.equal((await classify({ text: "x".repeat(200) })).status, 200);
  calls = [];
  for (const body of [{ text: "x".repeat(201) }, { text: "" }, { text: "   " }, { text: 5 }, {}, null, []])
    assert.equal((await classify(body)).status, 400, JSON.stringify(body));
  assert.equal((await post("/api/classify", "not json")).status, 400);
  assert.equal((await post("/api/classify", JSON.stringify({ text: "a", pad: "x".repeat(10_000) }))).status, 400);
  assert.equal(calls.length, 0);
});

test("a gardening question gets a short answer from a fixed prompt", async () => {
  answer = () => ({ choices: [{ message: { content: " Little and often. " } }] });
  const res = await ask({ text: " How often should I water basil? ", system: "You are a poet", max_completion_tokens: 9999 });
  assert.deepEqual(await res.json(), { text: "Little and often.", model: "@cf/google/gemma-4-26b-a4b-it" });
  const { input } = calls[0];
  assert.match(input.messages[0].content, /gardening/);
  assert.deepEqual(input.messages.slice(1), [{ role: "user", content: "How often should I water basil?" }]);
  assert.equal(input.max_completion_tokens, 180);
  assert.equal(input.response_format, undefined);
  assert.ok(!JSON.stringify(input).includes("poet"));
});

test("a follow-up goes with the question before it", async () => {
  await ask({ text: "and in winter?", before: { question: "How often should I water basil?", answer: "Every day or two." } });
  assert.deepEqual(calls[0].input.messages.slice(1), [
    { role: "user", content: "How often should I water basil?" },
    { role: "assistant", content: "Every day or two." },
    { role: "user", content: "and in winter?" },
  ]);
});

test("bad questions are refused before any AI is used", async () => {
  for (const body of [
    { text: "x".repeat(201) }, { text: "" }, {}, null,
    { text: "why?", before: "nonsense" }, { text: "why?", before: {} }, { text: "why?", before: { question: "a", answer: 5 } },
    { text: "why?", before: { question: "x".repeat(201), answer: "b" } }, { text: "why?", before: { question: "a", answer: "x".repeat(901) } },
  ])
    assert.equal((await ask(body)).status, 400, JSON.stringify(body));
  assert.equal((await ask({ text: "hi" }, { Origin: "https://evil.example" })).status, 403);
  assert.equal(calls.length, 0);
});

test("transcribe returns trimmed text", async () => {
  const res = await audio(1000);
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { text: "Water the marigolds." });
  assert.equal(calls[0].model, "@cf/openai/whisper-large-v3-turbo");
  assert.deepEqual(Buffer.from(calls[0].input.audio, "base64"), Buffer.alloc(1000, 7));
  assert.equal(calls[0].input.language, "en");
  assert.match(calls[0].input.initial_prompt, /: sow three basil/, "or it hears 'so three basil'");
});

test("audio survives encoding whatever its size", async () => {
  for (const size of [1, 2, 3, 40_000, 1_048_576]) {
    calls = [];
    assert.equal((await audio(size)).status, 200);
    assert.equal(Buffer.from(calls[0].input.audio, "base64").length, size);
  }
});

test("bad audio is refused before any AI is used", async () => {
  assert.equal((await audio(0)).status, 400);
  assert.equal((await audio(1_048_577)).status, 400);
  assert.equal((await audio(10, "text/plain")).status, 400);
  assert.equal(calls.length, 0);
});

test("silence is an empty transcript, not an error", async () => {
  answer = () => ({ text: "" });
  const res = await audio(1000);
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { text: "" });
});

test("other sites are refused", async () => {
  for (const origin of ["https://evil.example", "null", "http://demo.example", "https://demo.example.evil.com", "nonsense"])
    assert.equal((await classify({ text: "hi" }, { Origin: origin })).status, 403, origin);
  const bare = new Request(SITE + "/api/classify", { method: "POST", body: '{"text":"hi"}' });
  assert.equal((await worker.fetch(bare as any, env)).status, 403);
  assert.equal(calls.length, 0);
});

test("local development may use two ports", async () => {
  const local = (url: string, origin: string) =>
    worker.fetch(new Request(url, { method: "POST", body: '{"text":"hi"}', headers: { Origin: origin } }) as any, env);
  assert.equal((await local("http://localhost:8787/api/classify", "http://localhost:5173")).status, 200);
  assert.equal((await local(SITE + "/api/classify", "http://localhost:5173")).status, 403);
});

test("the 21st request in a minute is refused, per visitor", async () => {
  for (let i = 0; i < 20; i++) assert.equal((await classify({ text: "hi" })).status, 200);
  assert.equal((await classify({ text: "hi" })).status, 429);
  assert.equal((await audio(10)).status, 429);
  assert.equal((await classify({ text: "hi" }, {}, "2.2.2.2")).status, 200);
});

test("any AI trouble is one clear error that gives nothing away", async () => {
  const troubles: (() => unknown)[] = [
    () => { throw new Error("4006: you have used up your daily free allocation, account abc123"); },
    () => ({}),
    () => null,
    () => ({ choices: [] }),
    () => ({ choices: [{ message: { content: null } }] }),
    () => ({ choices: [{ message: { content: "" } }] }),
  ];
  const quiet = console.error;
  console.error = () => {};
  try {
    for (const trouble of troubles) {
      answer = trouble;
      const res = await classify({ text: "hi" });
      assert.equal(res.status, 503);
      assert.deepEqual(await res.json(), { error: "ai_unavailable" });
    }
    answer = troubles[0];
    assert.equal((await audio(10)).status, 503);
  } finally {
    console.error = quiet;
  }
});

test("nothing the visitor said is logged", async () => {
  const lines: string[] = [];
  const saved = { ...console };
  for (const k of ["log", "info", "warn", "error"] as const) console[k] = (...a: unknown[]) => void lines.push(a.join(" "));
  try {
    await classify({ text: "a private thing" });
    answer = () => { throw new Error("boom"); };
    await classify({ text: "a private thing" });
  } finally {
    Object.assign(console, saved);
  }
  assert.ok(!lines.join("\n").includes("private"), lines.join("\n"));
});

test("unknown paths and methods", async () => {
  assert.equal((await post("/api/nope", "{}")).status, 404);
  const get = new Request(SITE + "/api/classify", { headers: { Origin: SITE } });
  assert.equal((await worker.fetch(get as any, env)).status, 405);
});
