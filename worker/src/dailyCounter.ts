/**
 * Durable Object that holds one UTC day's usage and does check-and-add atomically (a single object, so concurrent
 * requests cannot both squeeze under the cap). SQLite-backed, which the Cloudflare free plan allows.
 * Added by clicky-windows. POST / with {"route":"chat"|"tts","amount":number} -> {"allowed":bool,"reason"?:...}.
 */
import { decide, type CappedRoute, type Usage } from "./dailyCap.ts";

export class DailyCounter {
  private state: { storage: { get(key: string): Promise<unknown>; put(key: string, value: unknown): Promise<void> } };

  constructor(state: DailyCounter["state"]) {
    this.state = state;
  }

  async fetch(request: Request): Promise<Response> {
    const { route, amount } = (await request.json()) as { route: CappedRoute; amount: number };
    const stored = (await this.state.storage.get("usage")) as Usage | undefined;
    const decision = decide(stored, route, amount, new Date());
    if (decision.allowed) {
      await this.state.storage.put("usage", decision.usage);
    }
    return new Response(JSON.stringify({ allowed: decision.allowed, reason: decision.reason }), {
      headers: { "content-type": "application/json" },
    });
  }
}
