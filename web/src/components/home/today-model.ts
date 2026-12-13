import type { Today, TodayItem } from "@/lib/notification-queries";

export const ITEM_KINDS = ["release", "step_done", "run_failed", "run_parked", "problem", "cost", "proposal", "report"] as const satisfies readonly TodayItem["kind"][];
export type ItemKind = (typeof ITEM_KINDS)[number];

export type TodayWindow = "seen" | "day" | "week";

export function windowOf(today: Pick<Today, "since" | "seen_at">): TodayWindow {
  if (today.seen_at === null) return "day";
  return Date.parse(today.since) > Date.parse(today.seen_at) + 1000 ? "week" : "seen";
}

export function countsByKind(items: readonly Pick<TodayItem, "kind">[]): { kind: ItemKind; count: number }[] {
  return ITEM_KINDS.map((kind) => ({ kind, count: items.filter((item) => item.kind === kind).length })).filter(({ count }) => count > 0);
}

export type SummaryWords = {
  asks: (count: number) => string;
  nothing: (asks: string, window: TodayWindow) => string;
  part: (kind: ItemKind, count: number) => string;
  changed: (asks: string, window: TodayWindow, parts: string, more: boolean) => string;
  list: (parts: string[]) => string;
};

export function summaryOf(today: Pick<Today, "since" | "seen_at" | "needs_you_count" | "items" | "caught_up">, words: SummaryWords): string {
  const window = windowOf(today);
  const asks = words.asks(today.needs_you_count);
  const counts = countsByKind(today.items);
  if (counts.length === 0) return words.nothing(asks, window);
  return words.changed(asks, window, words.list(counts.map(({ kind, count }) => words.part(kind, count))), !today.caught_up);
}

export function withLiveAsks(today: Today, live: number | null): Today {
  return live === null || live === today.needs_you_count ? today : { ...today, needs_you_count: live };
}
