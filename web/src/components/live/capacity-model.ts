import { type ApiSource } from "@/lib/queries";
import { queryOptions } from "@tanstack/react-query";

import { call } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { WARN_PERCENT, type UsageTone } from "@/components/data/usage-model";

export type CapacityPool = components["schemas"]["CapacityPool"];
export type CapacityWindow = components["schemas"]["CapacityWindow"];

export const CAPACITY_REFRESH_MS = 60_000;
export const STALE_REPORT_MS = 30 * 60_000;

export const capacityQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: ["me", "capacity"] as const,
    queryFn: ({ signal }) => call(api().GET("/v1/me/capacity", { signal })),
    refetchInterval: CAPACITY_REFRESH_MS,
  });

export const exhausted = (pool: CapacityPool) => pool.ready === 0 && pool.cooling > 0;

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

export const low = (pool: CapacityPool) => exhausted(pool) || peak(pool) >= WARN_PERCENT;

export function lowPools(pools: readonly CapacityPool[]): CapacityPool[] {
  return pools
    .filter(low)
    .sort((a, b) => Number(exhausted(b)) - Number(exhausted(a)) || peak(b) - peak(a) || a.id.localeCompare(b.id));
}

export function reportAge(pool: CapacityPool, now: number): { stale: boolean; minutes: number } | null {
  if (!pool.reported_at) return null;
  const minutes = Math.max(0, Math.floor((now - Date.parse(pool.reported_at)) / 60_000));
  return { stale: now - Date.parse(pool.reported_at) > STALE_REPORT_MS, minutes };
}

const NAMES: Record<string, string> = { claude: "Claude", zai: "Z.ai", anthropic: "Anthropic", openai: "OpenAI" };

export const providerName = (id: string) => NAMES[id] ?? id.charAt(0).toUpperCase() + id.slice(1);
