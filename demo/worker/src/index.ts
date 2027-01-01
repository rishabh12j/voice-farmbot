/**
 * The demo's only server code: speech to text, and two fixed prompts: one picks
 * a job, the other answers a gardening question. The visitor's browser does everything else.
 *
 * The page sends only what the visitor said. The prompts, model and limits are
 * set here, so this can't be used as a general-purpose AI. Nothing a visitor
 * says is stored or logged. The only thing kept is how many paid requests there
 * were today.
 */
import { Buffer } from "node:buffer";

import helper from "./answer.json" with { type: "json" };
import classifier from "./prompt.gen.json" with { type: "json" };

export interface Env {
  AI: Ai;
  LIMITER: RateLimit;
  /** A Hugging Face key that can only ask models: `npx wrangler secret put HF_TOKEN`.
   * With it, the AI runs there, paid per request, and Cloudflare is the spare. */
  HF_TOKEN?: string;
  ALLOWANCE?: DurableObjectNamespace;
}

const MODEL = "@cf/google/gemma-4-26b-a4b-it";
// The same model at Hugging Face, run by DeepInfra.
const HUGGING_FACE = "https://router.huggingface.co/v1/chat/completions";
const HF_MODEL = "google/gemma-4-26B-A4B-it";
const HF_PATIENCE_MS = 8000; // the page gives up after 20 s, and Cloudflare needs its turn
const PAID_A_DAY = 1000; // for everyone together: about 30 US cents
const TRANSCRIBER = "@cf/openai/whisper-large-v3-turbo";
const MAX_TEXT_CHARS = 200;
const MAX_ANSWER_CHARS = 900;
const MAX_TEXT_BODY = 8192;
const MAX_AUDIO_BYTES = 1024 * 1024;

const ROUTES: Record<string, (request: Request, env: Env) => Promise<Response>> = {
  "/api/classify": classify,
  "/api/answer": answer,
  "/api/transcribe": transcribe,
};

export default {
  async fetch(request, env): Promise<Response> {
    const url = new URL(request.url);
    const route = ROUTES[url.pathname];
    if (!route) return fail(404, "not_found");
    if (request.method !== "POST") return fail(405, "method_not_allowed");
    if (!sameSite(request.headers.get("Origin"), url)) return fail(403, "forbidden");
    const visitor = request.headers.get("CF-Connecting-IP") ?? "local";
    if (!(await env.LIMITER.limit({ key: visitor })).success) return fail(429, "too_fast");
    return route(request, env);
  },
} satisfies ExportedHandler<Env>;

async function classify(request: Request, env: Env): Promise<Response> {
  const body = await readBody(request, MAX_TEXT_BODY);
  const text = body && words(parse(body)?.text, MAX_TEXT_CHARS);
  if (!text) return fail(400, "bad_text");
  return chat(env, [
    { role: "system", content: classifier.prompt },
    { role: "user", content: text },
  ], { max_completion_tokens: 400, temperature: 0.1, response_format: { type: "json_object" } });
}

/** A gardening question, and the one before it so "and in winter?" makes sense.
 * The page only ever shows the answer. Both parts of the one before come from
 * the caller, so a stranger could put words in the helper's mouth; the short
 * answers and the request limit keep that from being worth much. */
async function answer(request: Request, env: Env): Promise<Response> {
  const body = await readBody(request, MAX_TEXT_BODY);
  const asked = body && parse(body);
  const text = words(asked?.text, MAX_TEXT_CHARS);
  if (!text) return fail(400, "bad_text");
  const messages = [{ role: "system", content: helper.prompt }];
  if (asked.before !== undefined) {
    const question = words(asked.before?.question, MAX_TEXT_CHARS);
    const answered = words(asked.before?.answer, MAX_ANSWER_CHARS);
    if (!question || !answered) return fail(400, "bad_text");
    messages.push({ role: "user", content: question }, { role: "assistant", content: answered });
  }
  return chat(env, [...messages, { role: "user", content: text }], { max_completion_tokens: 180, temperature: 0.2 });
}

function chat(env: Env, messages: { role: string; content: string }[], settings: object): Promise<Response> {
  const asked = { messages, ...settings, chat_template_kwargs: { enable_thinking: false } };
  return askAI(async () => {
    if (env.HF_TOKEN && (await mayPay(env))) {
      try {
        return { text: said(await askHuggingFace(env.HF_TOKEN, asked)), model: HF_MODEL };
      } catch (err) {
        console.error("Hugging Face failed, asking Cloudflare:", String(err));
      }
    }
    return { text: said(await env.AI.run(MODEL as any, asked as any)), model: MODEL };
  });
}

/** One more paid request today? If that can't be found out, no. */
async function mayPay({ ALLOWANCE }: Env): Promise<boolean> {
  try {
    if (!ALLOWANCE) return false;
    const reply = await ALLOWANCE.get(ALLOWANCE.idFromName("everyone")).fetch("https://allowance/");
    return (await reply.json()) === true;
  } catch (err) {
    console.error("The daily count failed:", String(err));
    return false;
  }
}

/** Counts the day's paid requests. There is one of these, so nobody gets round
 * the limit by coming from many places. */
export class DailyAllowance {
  state: DurableObjectState;

  constructor(state: DurableObjectState) {
    this.state = state;
  }

  async fetch(): Promise<Response> {
    const day = new Date().toISOString().slice(0, 10);
    const kept = await this.state.storage.get<{ day: string; used: number }>("paid");
    const used = kept?.day === day ? kept.used : 0;
    if (used >= PAID_A_DAY) return Response.json(false);
    await this.state.storage.put("paid", { day, used: used + 1 });
    return Response.json(true);
  }
}

async function askHuggingFace(key: string, { max_completion_tokens, ...asked }: any): Promise<unknown> {
  const reply = await fetch(HUGGING_FACE, {
    method: "POST",
    headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
    body: JSON.stringify({ ...asked, model: `${HF_MODEL}:deepinfra`, max_tokens: max_completion_tokens }),
    signal: AbortSignal.timeout(HF_PATIENCE_MS),
  });
  if (!reply.ok) throw new Error(`status ${reply.status}`);
  return reply.json();
}

function said(reply: any): string {
  const content = reply?.choices?.[0]?.message?.content;
  if (typeof content !== "string" || !content.trim()) throw new Error("empty reply");
  return content.trim();
}

async function transcribe(request: Request, env: Env): Promise<Response> {
  if (!request.headers.get("Content-Type")?.startsWith("audio/")) return fail(400, "bad_audio");
  const body = await readBody(request, MAX_AUDIO_BYTES);
  if (!body?.length) return fail(400, "bad_audio");
  return askAI(async () => {
    const reply: any = await env.AI.run(TRANSCRIBER, {
      audio: Buffer.from(body).toString("base64"),
      language: "en",
      vad_filter: true, // Whisper makes words up when it hears silence
      initial_prompt: "Commands for a garden robot: sow three basil, water the tomatoes, clear the weeds. Plants: basil, lettuce, marigold, pepper, scallion, spearmint, tomato.",
    } as any);
    if (typeof reply?.text !== "string") throw new Error("empty reply");
    return { text: reply.text.trim() };
  });
}

/** The daily allowance running out looks like any other AI error, on purpose:
 * the page does the same thing either way. */
async function askAI(ask: () => Promise<object>): Promise<Response> {
  try {
    return Response.json(await ask());
  } catch (err) {
    console.error("AI call failed:", String(err));
    return fail(503, "ai_unavailable");
  }
}

function parse(body: Uint8Array): any {
  try {
    return JSON.parse(new TextDecoder().decode(body));
  } catch {
    return null;
  }
}

/** Trimmed text, or null if it isn't text, is empty or is too long. */
function words(text: unknown, most: number): string | null {
  const trimmed = typeof text === "string" ? text.trim() : "";
  return trimmed && trimmed.length <= most ? trimmed : null;
}

/** The body, or null as soon as it passes ``limit`` bytes. */
async function readBody(request: Request, limit: number): Promise<Uint8Array | null> {
  if (!request.body) return null;
  const parts: Uint8Array[] = [];
  let size = 0;
  for await (const part of request.body as unknown as AsyncIterable<Uint8Array>) {
    size += part.length;
    if (size > limit) return null;
    parts.push(part);
  }
  return Buffer.concat(parts);
}

/** Only this site's own page may call the API. In local development the page
 * and the Worker run on different localhost ports. */
function sameSite(origin: string | null, url: URL): boolean {
  if (!origin || !URL.canParse(origin)) return false;
  const from = new URL(origin);
  if (from.hostname === "localhost" && url.hostname === "localhost") return true;
  return from.origin === url.origin;
}

function fail(status: number, error: string): Response {
  return Response.json({ error }, { status });
}
