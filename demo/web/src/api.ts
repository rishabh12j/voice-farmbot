/** Calls to the demo's own Worker. */

export class ApiError extends Error {
  constructor(readonly status: number) {
    super(`the server answered ${status}`);
  }
}

/** What to tell the visitor when a call fails. */
export function explain(err: unknown): string {
  return err instanceof ApiError && err.status === 429
    ? "That's a lot of commands at once. Give it a minute, then try again."
    : "The AI isn't available right now. It may have reached its free limit for today. The examples still work.";
}

export async function classify(text: string): Promise<string> {
  const response = await fetch("/api/classify", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
    signal: AbortSignal.timeout(20_000),
  });
  if (!response.ok) throw new ApiError(response.status);
  return (await response.json()).text;
}
