/**
 * Offline checks for dailyCap.ts. Run: node worker/src/dailyCap.check.ts   (Node 22.6+ strips the types itself)
 * Exits 1 on the first failed expectation.
 */
import {
  DAILY_CHAT_LIMIT,
  DAILY_TTS_CHAR_LIMIT,
  cappedRoute,
  decide,
  emptyUsage,
  limitBody,
  ttsCharacters,
  utcDay,
  type Usage,
} from "./dailyCap.ts";

let failures = 0;
function check(name: string, ok: boolean): void {
  console.log(`${ok ? "ok  " : "FAIL"} ${name}`);
  if (!ok) failures += 1;
}

const noon = new Date("2026-12-09T12:00:00Z");
const day = utcDay(noon);

check("utcDay uses UTC", utcDay(new Date("2026-12-09T23:59:59Z")) === "2026-12-09" && utcDay(new Date("2026-12-10T00:00:00Z")) === "2026-12-10");
check("routes: chat, chat-openai and tts are capped", cappedRoute("/chat") === "chat" && cappedRoute("/chat-openai") === "chat" && cappedRoute("/tts") === "tts");
check("routes: the token route is not capped", cappedRoute("/transcribe-token") === null && cappedRoute("/other") === null);

let usage: Usage | undefined = undefined;
for (let i = 0; i < DAILY_CHAT_LIMIT; i += 1) {
  const decision = decide(usage, "chat", 0, noon);
  if (!decision.allowed) {
    check(`chat request ${i + 1} should be allowed`, false);
    break;
  }
  usage = decision.usage;
}
check("exactly the limit of chat requests are allowed", usage?.chats === DAILY_CHAT_LIMIT);
const refused = decide(usage, "chat", 0, noon);
check("the next chat request is refused and nothing is added", !refused.allowed && refused.reason === "chat" && refused.usage.chats === DAILY_CHAT_LIMIT);
check("tts is counted separately from chat", decide(usage, "tts", 100, noon).allowed);

const nearlyFull: Usage = { day, chats: 0, ttsChars: DAILY_TTS_CHAR_LIMIT - 10 };
check("tts exactly at the limit is allowed", decide(nearlyFull, "tts", 10, noon).allowed);
const over = decide(nearlyFull, "tts", 11, noon);
check("tts over the limit is refused and unchanged", !over.allowed && over.reason === "tts" && over.usage.ttsChars === DAILY_TTS_CHAR_LIMIT - 10);
check("one huge tts request is refused on an empty day", !decide(undefined, "tts", DAILY_TTS_CHAR_LIMIT + 1, noon).allowed);
check("negative and fractional amounts cannot lower or confuse the count", decide(nearlyFull, "tts", -500, noon).usage.ttsChars === DAILY_TTS_CHAR_LIMIT - 10);

const yesterdayFull: Usage = { day: "2026-12-08", chats: DAILY_CHAT_LIMIT, ttsChars: DAILY_TTS_CHAR_LIMIT };
const fresh = decide(yesterdayFull, "chat", 0, noon);
check("a new UTC day starts from zero", fresh.allowed && fresh.usage.chats === 1 && fresh.usage.day === day && fresh.usage.ttsChars === 0);
check("the empty usage has the day", emptyUsage(day).chats === 0);

check("ttsCharacters reads the text field", ttsCharacters(JSON.stringify({ text: "hello", model_id: "x" })) === 5);
check("ttsCharacters is 0 for bad bodies", ttsCharacters("not json") === 0 && ttsCharacters("{}") === 0 && ttsCharacters('{"text":5}') === 0);

const body = JSON.parse(limitBody("chat"));
check("the 429 body has a message the app can show", body.error.type === "daily_limit" && body.error.message.includes("midnight UTC"));
check("the tts message says voice", JSON.parse(limitBody("tts")).error.message.includes("voice"));

if (failures > 0) {
  console.error(`${failures} check(s) failed`);
  process.exit(1);
}
console.log("all daily cap checks passed");
