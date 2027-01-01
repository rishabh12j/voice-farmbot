/** Calls to the demo's own Worker. */

export class ApiError extends Error {
  constructor(readonly status: number) {
    super(`the server answered ${status}`);
  }
}

const TOO_FAST = "That's a lot of commands at once. Give it a minute, then try again.";
const tooFast = (err: unknown) => err instanceof ApiError && err.status === 429;

/** What to tell the visitor when a call fails. */
export const explain = (err: unknown) =>
  tooFast(err) ? TOO_FAST
  : "The AI isn't available right now. It may have reached its free limit for today. The examples still work.";
export const explainUnheard = (err: unknown) =>
  tooFast(err) ? TOO_FAST
  : "I can't turn speech into text right now. The free limit for today may be used up. You can still try an example.";

/** What the AI makes of `text`, as it wrote it. */
export const classify = (text: string) => post("/api/classify", "application/json", JSON.stringify({ text }));

export const explainUnanswered = (err: unknown) =>
  tooFast(err) ? TOO_FAST
  : "I can't answer questions right now. The free limit for today may be used up. I can still look after the bed.";

export interface Asked {
  question: string;
  answer: string;
}
/** The helper's answer to a gardening question. `before`: the last one, so "and in winter?" makes sense. */
export const answer = (text: string, before?: Asked) => post("/api/answer", "application/json", JSON.stringify({ text, before }));

/** The words in a recording; empty if there were none. */
export const transcribe = (clip: Blob) => post("/api/transcribe", clip.type, clip);

async function post(path: string, type: string, body: BodyInit): Promise<string> {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": type },
    body,
    signal: AbortSignal.timeout(20_000),
  });
  if (!response.ok) throw new ApiError(response.status);
  return (await response.json()).text;
}
