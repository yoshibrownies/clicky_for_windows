/**
 * Daily cap rules (pure, no Cloudflare types, so `node worker/src/dailyCap.check.ts` can test them offline).
 *
 * One UTC day at a time: at most DAILY_CHAT_LIMIT requests to /chat + /chat-openai together, and at most
 * DAILY_TTS_CHAR_LIMIT characters sent to /tts. Added by clicky-windows; the upstream routes are untouched.
 */

export const DAILY_CHAT_LIMIT = 600;
export const DAILY_TTS_CHAR_LIMIT = 60_000;

export type CappedRoute = "chat" | "tts";

export interface Usage {
  day: string; // "YYYY-MM-DD" in UTC
  chats: number;
  ttsChars: number;
}

export interface Decision {
  allowed: boolean;
  usage: Usage; // the usage after this request when allowed, unchanged when refused
  reason?: "chat" | "tts";
}

export function utcDay(now: Date): string {
  return now.toISOString().slice(0, 10);
}

/** Which capped route a path belongs to, or null for routes that are not capped. */
export function cappedRoute(pathname: string): CappedRoute | null {
  if (pathname === "/chat" || pathname === "/chat-openai") return "chat";
  if (pathname === "/tts") return "tts";
  return null;
}

/** Characters of speech in a /tts body ({"text": "..."}); 0 when the body is not that shape. */
export function ttsCharacters(body: string): number {
  try {
    const parsed = JSON.parse(body);
    return typeof parsed?.text === "string" ? parsed.text.length : 0;
  } catch {
    return 0;
  }
}

export function emptyUsage(day: string): Usage {
  return { day, chats: 0, ttsChars: 0 };
}

/** Check-and-add. A new UTC day starts from zero. A request that alone exceeds the cap is still refused. */
export function decide(stored: Usage | undefined, route: CappedRoute, amount: number, now: Date): Decision {
  const day = utcDay(now);
  const usage = stored && stored.day === day ? stored : emptyUsage(day);
  if (route === "chat") {
    if (usage.chats + 1 > DAILY_CHAT_LIMIT) return { allowed: false, usage, reason: "chat" };
    return { allowed: true, usage: { ...usage, chats: usage.chats + 1 } };
  }
  const chars = Math.max(0, Math.floor(amount));
  if (usage.ttsChars + chars > DAILY_TTS_CHAR_LIMIT) return { allowed: false, usage, reason: "tts" };
  return { allowed: true, usage: { ...usage, ttsChars: usage.ttsChars + chars } };
}

/** The body of the 429: `error.message` is what the Clicky app shows or speaks. */
export function limitBody(reason: "chat" | "tts"): string {
  const message =
    reason === "chat"
      ? "Clicky has used today's question allowance. It resets at midnight UTC."
      : "Clicky has used today's voice allowance. It resets at midnight UTC.";
  return JSON.stringify({ error: { type: "daily_limit", message } });
}
