/**
 * Clicky Proxy Worker
 *
 * Proxies requests to Claude and ElevenLabs APIs so the app never
 * ships with raw API keys. Keys are stored as Cloudflare secrets.
 *
 * Routes:
 *   POST /chat  → Anthropic Messages API (streaming)
 *   POST /tts   → ElevenLabs TTS API
 *   POST /chat-openai → OpenAI Chat Completions API (streaming); added by clicky-windows
 *
 * Added by clicky-windows: a daily cap in front of /chat, /chat-openai and /tts (see dailyCap.ts). The routes
 * themselves are unchanged; the cap fails open if the counter is missing or unreachable.
 */
import { DailyCounter } from "./dailyCounter.ts";
import { cappedRoute, limitBody, ttsCharacters, type CappedRoute } from "./dailyCap.ts";

export { DailyCounter };

const CAP_TIMEOUT_MS = 2000;

interface Env {
  ANTHROPIC_API_KEY: string;
  ELEVENLABS_API_KEY: string;
  ELEVENLABS_VOICE_ID: string;
  ASSEMBLYAI_API_KEY: string;
  // Optional: only needed when the app uses an OpenAI model.
  OPENAI_API_KEY?: string;
  // Optional: without it there is no daily cap.
  DAILY_COUNTER?: { idFromName(name: string): unknown; get(id: unknown): { fetch(request: Request): Promise<Response> } };
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);

    if (request.method !== "POST") {
      return new Response("Method not allowed", { status: 405 });
    }

    const route = cappedRoute(url.pathname);
    if (route !== null) {
      const refusal = await checkDailyCap(request, env, route);
      if (refusal !== null) return refusal;
    }

    try {
      if (url.pathname === "/chat") {
        return await handleChat(request, env);
      }

      if (url.pathname === "/tts") {
        return await handleTTS(request, env);
      }

      if (url.pathname === "/transcribe-token") {
        return await handleTranscribeToken(env);
      }

      if (url.pathname === "/chat-openai") {
        return await handleOpenAIChat(request, env);
      }
    } catch (error) {
      console.error(`[${url.pathname}] Unhandled error:`, error);
      return new Response(
        JSON.stringify({ error: String(error) }),
        { status: 500, headers: { "content-type": "application/json" } }
      );
    }

    return new Response("Not found", { status: 404 });
  },
};

/** A 429 response when today's allowance is used up, else null. Any failure of the counter lets the request through. */
async function checkDailyCap(request: Request, env: Env, route: CappedRoute): Promise<Response | null> {
  if (!env.DAILY_COUNTER) return null;
  try {
    const amount = route === "tts" ? ttsCharacters(await request.clone().text()) : 0;
    const counter = env.DAILY_COUNTER.get(env.DAILY_COUNTER.idFromName("global"));
    const answer = await Promise.race([
      counter.fetch(new Request("https://counter/", { method: "POST", body: JSON.stringify({ route, amount }) })),
      new Promise<never>((_, reject) => setTimeout(() => reject(new Error("counter timeout")), CAP_TIMEOUT_MS)),
    ]);
    const result = (await answer.json()) as { allowed: boolean; reason?: CappedRoute };
    if (result.allowed) return null;
    return new Response(limitBody(result.reason ?? route), {
      status: 429,
      headers: { "content-type": "application/json", "retry-after": "3600" },
    });
  } catch (error) {
    console.error("[daily cap] counter unreachable, letting the request through:", error);
    return null;
  }
}

async function handleChat(request: Request, env: Env): Promise<Response> {
  const body = await request.text();

  const response = await fetch("https://api.anthropic.com/v1/messages", {
    method: "POST",
    headers: {
      "x-api-key": env.ANTHROPIC_API_KEY,
      "anthropic-version": "2023-06-01",
      "content-type": "application/json",
    },
    body,
  });

  if (!response.ok) {
    const errorBody = await response.text();
    console.error(`[/chat] Anthropic API error ${response.status}: ${errorBody}`);
    return new Response(errorBody, {
      status: response.status,
      headers: { "content-type": "application/json" },
    });
  }

  return new Response(response.body, {
    status: response.status,
    headers: {
      "content-type": response.headers.get("content-type") || "text/event-stream",
      "cache-control": "no-cache",
    },
  });
}

async function handleTranscribeToken(env: Env): Promise<Response> {
  const response = await fetch(
    "https://streaming.assemblyai.com/v3/token?expires_in_seconds=480",
    {
      method: "GET",
      headers: {
        authorization: env.ASSEMBLYAI_API_KEY,
      },
    }
  );

  if (!response.ok) {
    const errorBody = await response.text();
    console.error(`[/transcribe-token] AssemblyAI token error ${response.status}: ${errorBody}`);
    return new Response(errorBody, {
      status: response.status,
      headers: { "content-type": "application/json" },
    });
  }

  const data = await response.text();
  return new Response(data, {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

async function handleTTS(request: Request, env: Env): Promise<Response> {
  const body = await request.text();
  const voiceId = env.ELEVENLABS_VOICE_ID;

  const response = await fetch(
    `https://api.elevenlabs.io/v1/text-to-speech/${voiceId}`,
    {
      method: "POST",
      headers: {
        "xi-api-key": env.ELEVENLABS_API_KEY,
        "content-type": "application/json",
        accept: "audio/mpeg",
      },
      body,
    }
  );

  if (!response.ok) {
    const errorBody = await response.text();
    console.error(`[/tts] ElevenLabs API error ${response.status}: ${errorBody}`);
    return new Response(errorBody, {
      status: response.status,
      headers: { "content-type": "application/json" },
    });
  }

  return new Response(response.body, {
    status: response.status,
    headers: {
      "content-type": response.headers.get("content-type") || "audio/mpeg",
    },
  });
}

async function handleOpenAIChat(request: Request, env: Env): Promise<Response> {
  if (!env.OPENAI_API_KEY) {
    return new Response(
      JSON.stringify({
        error: { message: "OPENAI_API_KEY is not set on the Worker. Run: npx wrangler secret put OPENAI_API_KEY" },
      }),
      { status: 500, headers: { "content-type": "application/json" } }
    );
  }

  const body = await request.text();

  const response = await fetch("https://api.openai.com/v1/chat/completions", {
    method: "POST",
    headers: {
      authorization: `Bearer ${env.OPENAI_API_KEY}`,
      "content-type": "application/json",
    },
    body,
  });

  if (!response.ok) {
    const errorBody = await response.text();
    console.error(`[/chat-openai] OpenAI API error ${response.status}: ${errorBody}`);
    return new Response(errorBody, {
      status: response.status,
      headers: { "content-type": "application/json" },
    });
  }

  return new Response(response.body, {
    status: response.status,
    headers: {
      "content-type": response.headers.get("content-type") || "text/event-stream",
      "cache-control": "no-cache",
    },
  });
}
