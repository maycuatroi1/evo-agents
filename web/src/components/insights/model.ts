import type { RunFigures, RunStats } from "./queries";

export const CHART_HEIGHT = 224;

export type Figures = {
  done: number;
  failed: number;
  lost: number;
  cancelled: number;
  stopped: number;
  ended: number;
  failing: number;
  counted: number;
  rate: number | null;
  p50: number | null;
  p90: number | null;
  cacheRead: number;
  input: number;
  output: number;
  reasoning: number;
  tokens: number;
  withUsage: number;
};

export type DayRow = Figures & { day: string };

export const OUTCOME_SERIES = ["done", "failed", "stopped"] as const;
export type OutcomeSeries = (typeof OUTCOME_SERIES)[number];

export const TOKEN_SERIES = ["cacheRead", "input", "output", "reasoning"] as const;
export type TokenSeries = (typeof TOKEN_SERIES)[number];

export const DURATION_SERIES = ["p50", "p90"] as const;
export type DurationSeries = (typeof DURATION_SERIES)[number];

export const SERIES_COLORS = {
  done: "var(--success-solid)",
  failed: "var(--danger-solid)",
  stopped: "var(--neutral-solid)",
  lost: "var(--neutral-solid)",
  cancelled: "var(--neutral-solid)",
  rate: "var(--danger-solid)",
  p50: "var(--chart-1)",
  p90: "var(--chart-2)",
  cacheRead: "var(--chart-5)",
  input: "var(--chart-1)",
  output: "var(--chart-3)",
  reasoning: "var(--chart-4)",
} as const;
export type SeriesKey = keyof typeof SERIES_COLORS;

export function figuresOf(source: RunFigures): Figures {
  const { done, failed, lost, cancelled } = source;
  const failing = failed + lost;
  const counted = done + failing;
  const tokens = source.cache_read_tokens + source.input_tokens + source.output_tokens + source.reasoning_tokens;
  return {
    done,
    failed,
    lost,
    cancelled,
    stopped: lost + cancelled,
    ended: done + failed + lost + cancelled,
    failing,
    counted,
    rate: counted > 0 ? failing / counted : null,
    p50: source.p50_seconds,
    p90: source.p90_seconds,
    cacheRead: source.cache_read_tokens,
    input: source.input_tokens,
    output: source.output_tokens,
    reasoning: source.reasoning_tokens,
    tokens,
    withUsage: source.runs_with_usage,
  };
}

export function dayRows(stats: Pick<RunStats, "by_day">): DayRow[] {
  return stats.by_day.map((day) => ({ day: day.day, ...figuresOf(day) }));
}

export function stackEnds<K extends string>(row: Record<K, number>, keys: readonly K[]): { bottom: K | null; top: K | null } {
  const shown = keys.filter((key) => row[key] > 0);
  return { bottom: shown[0] ?? null, top: shown[shown.length - 1] ?? null };
}

export function utcMidnight(day: string): Date {
  return new Date(`${day}T00:00:00Z`);
}

export function durationParts(total: number): { hours: number; minutes: number; seconds: number } {
  const whole = Math.max(0, Math.round(total));
  return { hours: Math.floor(whole / 3600), minutes: Math.floor(whole / 60) % 60, seconds: whole % 60 };
}

const DURATION_STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10_800, 21_600, 43_200, 86_400];

export function durationTicks(max: number, count = 4): number[] {
  const top = Number.isFinite(max) && max > 0 ? max : 60;
  const step = DURATION_STEPS.find((candidate) => candidate * count >= top) ?? Math.ceil(top / count / 86_400) * 86_400;
  const steps = Math.max(1, Math.ceil(top / step));
  return Array.from({ length: steps + 1 }, (_, index) => index * step);
}

export function longestDuration(rows: readonly Pick<DayRow, "p50" | "p90">[]): number {
  return rows.reduce((max, row) => Math.max(max, row.p90 ?? 0, row.p50 ?? 0), 0);
}
