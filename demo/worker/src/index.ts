/**
 * The demo's only server code: speech to text, and one fixed classification
 * prompt. The visitor's browser does everything else.
 *
 * The page sends only what the visitor said. The prompt, model and limits are
 * set here, so this can't be used as a general-purpose AI. Nothing a visitor
 * says is stored or logged.
 */
import { Buffer } from "node:buffer";

import classifier from "./prompt.gen.json" with { type: "json" };

export interface Env {
  AI: Ai;
  LIMITER: RateLimit;
}

const CLASSIFIER = "@cf/google/gemma-4-26b-a4b-it";
const TRANSCRIBER = "@cf/openai/whisper-large-v3-turbo";
const MAX_TEXT_CHARS = 200;
const MAX_TEXT_BODY = 4096;
const MAX_AUDIO_BYTES = 1024 * 1024;

const ROUTES: Record<string, (request: Request, env: Env) => Promise<Response>> = {
  "/api/classify": classify,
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
  const text = body && spokenText(body);
  if (!text) return fail(400, "bad_text");
  return askAI(async () => {
    const reply: any = await env.AI.run(CLASSIFIER as any, {
      messages: [
        { role: "system", content: classifier.prompt },
        { role: "user", content: text },
      ],
      max_completion_tokens: 400,
      temperature: 0.1,
      response_format: { type: "json_object" },
      chat_template_kwargs: { enable_thinking: false },
    } as any);
    const content = reply?.choices?.[0]?.message?.content;
    if (typeof content !== "string" || !content) throw new Error("empty reply");
    return { text: content, model: CLASSIFIER };
  });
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
      initial_prompt: "Commands for a garden robot: basil, lettuce, marigold, pepper, scallion, spearmint, tomato.",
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

function spokenText(body: Uint8Array): string | null {
  try {
    const text = JSON.parse(new TextDecoder().decode(body))?.text;
    if (typeof text !== "string") return null;
    const trimmed = text.trim();
    return trimmed.length <= MAX_TEXT_CHARS ? trimmed : null;
  } catch {
    return null;
  }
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
