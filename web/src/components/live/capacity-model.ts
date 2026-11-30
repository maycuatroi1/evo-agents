import { type ApiSource } from "@/lib/queries";
import { queryOptions } from "@tanstack/react-query";

import { call } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { WARN_PERCENT, type UsageTone } from "@/components/data/usage-model";

/**
 * What the Capacity chip shows (GET /v1/me/capacity, docs/credentials.md, section "Accounts"): one pool per provider
 * the visitor may lease, with the window of its account that has the most room. The chip shows only when a pool runs
 * low, so most of the time it costs the top bar nothing.
 */
export type CapacityPool = components["schemas"]["CapacityPool"];
export type CapacityWindow = components["schemas"]["CapacityWindow"];

/** The chip reads what the hub stored once a minute; the hub calls no provider for it. */
export const CAPACITY_REFRESH_MS = 60_000;
/** A report older than this says its age in the popover. */
export const STALE_REPORT_MS = 30 * 60_000;

export const capacityQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: ["me", "capacity"] as const,
    queryFn: ({ signal }) => call(api().GET("/v1/me/capacity", { signal })),
    refetchInterval: CAPACITY_REFRESH_MS,
  });

/** No account of the pool can be taken now: every one cools down. */
export const exhausted = (pool: CapacityPool) => pool.ready === 0 && pool.cooling > 0;

/** The window of the pool that is nearest its end, session before weekly on a tie; null when none was reported. */
export function hottest(pool: CapacityPool): { name: "session" | "weekly"; window: CapacityWindow } | null {
  const found = [
    ...(pool.session ? [{ name: "session" as const, window: pool.session }] : []),
    ...(pool.weekly ? [{ name: "weekly" as const, window: pool.weekly }] : []),
  ];
  return found.reduce<(typeof found)[number] | null>((best, one) => (best === null || one.window.percent > best.window.percent ? one : best), null);
}

export const peak = (pool: CapacityPool) => hottest(pool)?.window.percent ?? 0;

export function toneOf(percent: number): UsageTone {
  return percent >= 100 ? "danger" : percent >= WARN_PERCENT ? "warning" : "normal";
}

/** Whether the pool is low: a window at 80% or more, or no account to take. */
export const low = (pool: CapacityPool) => exhausted(pool) || peak(pool) >= WARN_PERCENT;

/**
 * The pools that are low, the most urgent first: those with no account to take, then by the share used. The first is
 * the one the chip names; the others fold into "+N". Empty when every pool is under 80% in every window and has an
 * account to take: the chip does not render.
 */
export function lowPools(pools: readonly CapacityPool[]): CapacityPool[] {
  return pools
    .filter(low)
    .sort((a, b) => Number(exhausted(b)) - Number(exhausted(a)) || peak(b) - peak(a) || a.id.localeCompare(b.id));
}

/** Whether the pool's report is older than STALE_REPORT_MS at `now`, and its age in minutes. */
export function reportAge(pool: CapacityPool, now: number): { stale: boolean; minutes: number } | null {
  if (!pool.reported_at) return null;
  const minutes = Math.max(0, Math.floor((now - Date.parse(pool.reported_at)) / 60_000));
  return { stale: now - Date.parse(pool.reported_at) > STALE_REPORT_MS, minutes };
}

const NAMES: Record<string, string> = { claude: "Claude", zai: "Z.ai", anthropic: "Anthropic", openai: "OpenAI" };

/** How a provider reads: its known name, else its id with the first letter capital. */
export const providerName = (id: string) => NAMES[id] ?? id.charAt(0).toUpperCase() + id.slice(1);
