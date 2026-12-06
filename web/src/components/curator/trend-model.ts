export const TREND_HEIGHT = 224;

export const TREND_COLORS = ["var(--chart-1)", "var(--chart-2)", "var(--chart-3)", "var(--chart-4)", "var(--chart-5)"] as const;

export type TrendSeries = {
  key: string;
  label: string;
  color: string;
};

export type TrendRow = {
  at: string;
  tick: string;
  title: string;
  values: Record<string, number | null>;
};

export type TrendKind = "bars" | "lines";

export type TrendFormat = (value: number) => string;

export function series(keys: readonly { key: string; label: string }[]): TrendSeries[] {
  return keys.map((item, index) => ({ ...item, color: TREND_COLORS[index % TREND_COLORS.length] }));
}

export function chartData(rows: readonly TrendRow[]): Record<string, string | number | null>[] {
  return rows.map((row) => ({ at: row.at, tick: row.tick, title: row.title, ...row.values }));
}

export function stackEnds(values: Record<string, number | null>, keys: readonly string[]): { bottom: string | null; top: string | null } {
  const shown = keys.filter((key) => (values[key] ?? 0) > 0);
  return { bottom: shown[0] ?? null, top: shown[shown.length - 1] ?? null };
}

export function stackTotal(values: Record<string, number | null>, keys: readonly string[]): number | null {
  const held = keys.map((key) => values[key]).filter((value): value is number => typeof value === "number");
  return held.length > 0 ? held.reduce((sum, value) => sum + value, 0) : null;
}

export function hasValues(rows: readonly TrendRow[], keys: readonly string[]): boolean {
  return rows.some((row) => keys.some((key) => typeof row.values[key] === "number"));
}

export function segmentPath(x: number, y: number, width: number, height: number, round: boolean): string {
  const r = round ? Math.min(4, width / 2, height) : 0;
  if (r <= 0) return `M${x},${y}h${width}v${height}h${-width}Z`;
  return `M${x},${y + height}V${y + r}A${r},${r} 0 0 1 ${x + r},${y}H${x + width - r}A${r},${r} 0 0 1 ${x + width},${y + r}V${y + height}Z`;
}

export function latest(rows: readonly TrendRow[], key: string): number | null {
  for (let index = rows.length - 1; index >= 0; index -= 1) {
    const value = rows[index].values[key];
    if (typeof value === "number") return value;
  }
  return null;
}

export function sparkValues(rows: readonly TrendRow[], key: string): number[] | null {
  const held = rows.filter((row) => typeof row.values[key] === "number");
  return held.length >= 2 ? rows.map((row) => row.values[key] ?? 0) : null;
}
