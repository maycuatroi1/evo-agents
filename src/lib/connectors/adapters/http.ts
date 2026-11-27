import { connectorById, type AdapterConnector } from "../registry";
import { ProviderError, type AdapterContext, type Step, type Usage } from "./types";

// What the adapters share: a JSON call that turns a refusal into a ProviderError naming the status only, the price of
// a model, the sizes each provider takes, and the check that a URL a provider hands back stays on its own host before
// the key is sent to it.

export const retryable = (status: number) => status === 408 || status === 409 || status === 429 || status >= 500;

/** The provider's own words for an error, cut short and stripped of any credential value of the call. */
function reason(body: unknown, ctx: AdapterContext): string {
  const pick = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v : null);
  const b = body as Record<string, unknown> | null;
  const err = b && typeof b === "object" ? (b.error as Record<string, unknown> | string | undefined) : undefined;
  let text =
    pick(typeof err === "object" && err ? err.message : err) ??
    pick(b?.message) ??
    pick(b?.detail) ??
    pick(b?.failure) ??
    pick(b?.en_message) ??
    "";
  for (const v of Object.values(ctx.credentials)) if (v) text = text.split(v).join("[key]");
  return text.replace(/\s+/g, " ").slice(0, 160);
}

export async function callJson<T>(ctx: AdapterContext, provider: string, url: string, init: RequestInit): Promise<T> {
  const res = await ctx.http(url, { ...init, redirect: "error" });
  const text = await res.text();
  let body: unknown = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = null;
  }
  if (!res.ok) {
    const why = reason(body, ctx);
    throw new ProviderError(res.status, `${provider} answered ${res.status}${why ? `: ${why}` : ""}`, retryable(res.status));
  }
  if (body === null) throw new ProviderError(res.status, `${provider} answered without JSON`, false);
  return body as T;
}

/** Run an adapter step and turn a thrown refusal into a failed step, as the job runner reads it. */
export async function step(fn: () => Promise<Step>): Promise<Step> {
  try {
    return await fn();
  } catch (e) {
    if (e instanceof ProviderError) return { state: "failed", error: e.message, retryable: e.retryable };
    // A network error: the provider may answer next time.
    return { state: "failed", error: e instanceof Error ? e.message.slice(0, 160) : "the call failed", retryable: true };
  }
}

export function priceOf(connector: string, model: string): number {
  const c = connectorById(connector) as AdapterConnector | undefined;
  return c?.route === "adapter" ? (c.models.find((m) => m.id === model)?.price ?? 0) : 0;
}

export function usage(units: number, price: number): Usage {
  return { units, costUsd: Math.round(units * price * 10_000) / 10_000 };
}

/** An https URL on `host` or one of its subdomains: where a provider's poll or result URL must point before the
 * adapter sends the key to it. */
export function onHost(raw: unknown, ...hosts: string[]): string | null {
  if (typeof raw !== "string") return null;
  try {
    const u = new URL(raw);
    if (u.protocol !== "https:") return null;
    return hosts.some((h) => u.hostname === h || u.hostname.endsWith(`.${h}`)) ? u.toString() : null;
  } catch {
    return null;
  }
}

/** An https URL anywhere: a provider's CDN link for a result, fetched without the key. */
export function httpsUrl(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  try {
    return new URL(raw).protocol === "https:" ? raw : null;
  } catch {
    return null;
  }
}

/** The aspect ratios the workspace asks for, mapped to the nearest one a provider takes. */
export function nearestRatio(ratio: string | undefined, allowed: readonly string[], fallback: string): string {
  if (!ratio) return fallback;
  if (allowed.includes(ratio)) return ratio;
  const [w, h] = ratio.split(":").map(Number);
  if (!w || !h) return fallback;
  const want = w / h;
  let best = fallback;
  let gap = Infinity;
  for (const r of allowed) {
    const [a, b] = r.split(":").map(Number);
    const d = Math.abs(Math.log(a! / b!) - Math.log(want));
    if (d < gap) {
      gap = d;
      best = r;
    }
  }
  return best;
}

export function fromBase64(data: string): Uint8Array {
  return new Uint8Array(Buffer.from(data, "base64"));
}

export const contentTypeOf = (output: "image" | "video" | "audio") => ({ image: "image/png", video: "video/mp4", audio: "audio/mpeg" })[output];

/** A call whose answer is media in the body (ElevenLabs, Viettel AI, a finished FPT.AI file). A JSON answer on a
 * success is the provider saying no in its own format. */
export async function callBytes(
  ctx: AdapterContext,
  provider: string,
  url: string,
  init: RequestInit,
): Promise<{ bytes: Uint8Array; contentType: string }> {
  const res = await ctx.http(url, { ...init, redirect: "error" });
  const contentType = (res.headers.get("content-type") ?? "").split(";")[0]!.trim();
  if (!res.ok || contentType === "application/json") {
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {
      body = null;
    }
    const why = reason(body, ctx);
    const status = res.ok ? 422 : res.status;
    throw new ProviderError(status, `${provider} answered ${status}${why ? `: ${why}` : ""}`, retryable(status));
  }
  return { bytes: new Uint8Array(await res.arrayBuffer()), contentType: contentType || "application/octet-stream" };
}

/** The usage of a voice call: units are the characters read, the cost is the price per 1,000 of them times the
 * share of 1,000 actually sent. */
export function charUsage(chars: number, pricePerKchar: number): Usage {
  return { units: chars, costUsd: Math.round((chars / 1000) * pricePerKchar * 10_000) / 10_000 };
}
