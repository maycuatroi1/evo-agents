import type { components } from "@/lib/api/schema";

type Schemas = components["schemas"];
export type MachineDetail = Schemas["MachineDetail"];
export type MachineSample = Schemas["MachineSample"];
export type MachineLoginCount = Schemas["MachineLoginCount"];
type Worker = Schemas["Worker"];

/**
 * How the web reads one machine of GET /v1/machines/{key} (docs/workers.md, Machines; web/DESIGN.md, Machine page): the
 * range of its charts, the series and peaks they draw, the disk's thresholds and trend, the logins
 * of its runtimes and what Update all now and Drain all reach. The hub buckets the samples and counts the minutes; the
 * web only picks, words and draws them. Pure functions, shared by the machine page, the worker page and their tests.
 */

export const MACHINE_RANGES = ["1h", "24h", "7d"] as const;
export type MachineRange = (typeof MACHINE_RANGES)[number];
export const DEFAULT_RANGE: MachineRange = "24h";

/** The range of the Health card: 24 hours unless the URL says `?range=1h` or `?range=7d`. */
export function readRange(source: { get(name: string): string | null }): MachineRange {
  const value = source.get("range");
  return (MACHINE_RANGES as readonly string[]).includes(value ?? "") ? (value as MachineRange) : DEFAULT_RANGE;
}

const HOUR_MS = 3_600_000;
const DAY_MS = 24 * HOUR_MS;
export const RANGE_MS: Record<MachineRange, number> = { "1h": HOUR_MS, "24h": DAY_MS, "7d": 7 * DAY_MS };

/** The ticks under a chart: five, from the start of the range to now, as hours (or days) before now. */
export function rangeTicks(range: MachineRange): { ago: number; unit: "minutes" | "hours" | "days" }[] {
  if (range === "1h") return [60, 45, 30, 15, 0].map((ago) => ({ ago, unit: "minutes" as const }));
  if (range === "24h") return [24, 18, 12, 6, 0].map((ago) => ({ ago, unit: "hours" as const }));
  return [7, 5, 3, 1, 0].map((ago) => ({ ago, unit: "days" as const }));
}

// The series of the Health card.

export type ChartMetric = "cpu" | "memory" | "disk";
export type ChartPoint = { at: number; value: number | null };

const SERIES: Record<ChartMetric, keyof MachineSample> = { cpu: "cpu_pct", memory: "memory_used_pct", disk: "disk_free_gb_min" };
const PEAKS: Record<ChartMetric, keyof MachineSample> = { cpu: "cpu_pct_max", memory: "memory_used_pct_max", disk: "disk_free_gb_min" };

function figure(sample: MachineSample, key: keyof MachineSample): number | null {
  const value = sample[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/**
 * The points of one chart, oldest first, each bucket at its start. A bucket the hub left out (no sample in it) breaks
 * the line: a point with no value goes in where the gap between two buckets is more than one and a half of them.
 */
export function chartPoints(samples: readonly MachineSample[], metric: ChartMetric, bucketMinutes: number): ChartPoint[] {
  const step = bucketMinutes * 60_000;
  const points: ChartPoint[] = [];
  let previous: number | null = null;
  for (const sample of samples) {
    const at = Date.parse(sample.at);
    if (!Number.isFinite(at)) continue;
    if (previous !== null && at - previous > step * 1.5) points.push({ at: previous + step, value: null });
    points.push({ at, value: figure(sample, SERIES[metric]) });
    previous = at;
  }
  return points;
}

/** The highest value of CPU or memory over the range, or the lowest free disk, with when; null without a figure. */
export function chartPeak(samples: readonly MachineSample[], metric: ChartMetric): { value: number; at: number } | null {
  let found: { value: number; at: number } | null = null;
  for (const sample of samples) {
    const value = figure(sample, PEAKS[metric]);
    const at = Date.parse(sample.at);
    if (value === null || !Number.isFinite(at)) continue;
    const better = found === null || (metric === "disk" ? value < found.value : value > found.value);
    if (better) found = { value, at };
  }
  return found;
}

/** The lowest and highest value a chart draws, or null when it has none. */
export function chartSpan(points: readonly ChartPoint[]): { min: number; max: number } | null {
  const values = points.map((point) => point.value).filter((value): value is number => value !== null);
  return values.length === 0 ? null : { min: Math.min(...values), max: Math.max(...values) };
}

/** Whether its daemon held runs back for want of memory in any bucket: a stall at the daemon's default limit. */
export const MEMORY_STALL_MAX = 10;

export function heldBackInRange(samples: readonly MachineSample[]): boolean {
  return samples.some((sample) => (figure(sample, "stall_pct_max") ?? 0) >= MEMORY_STALL_MAX);
}

/** CPU saturated: the hub's state reads pressure; the chart draws a line at this share of the processors in use. */
export const CPU_SATURATED_LINE = 90;

// The disk: its thresholds, its trend and the note over the page.

/** The hub's `machines.LOW_SOON_FACTOR`: disk low soon under 1.5 times the reserve. */
export const LOW_SOON_FACTOR = 1.5;

export type DiskLines = { reserveGb: number; lowSoonGb: number; resumeGb: number | null };

/** Where runs stop (the reserve), where the hub says low soon, and where a machine whose disk was low takes runs again. */
export function diskLines(disk: MachineDetail["disk"]): DiskLines | null {
  const reserve = disk?.reserve_gb;
  if (typeof reserve !== "number" || reserve <= 0) return null;
  const headroom = disk?.headroom_gb;
  return { reserveGb: reserve, lowSoonGb: reserve * LOW_SOON_FACTOR, resumeGb: typeof headroom === "number" ? reserve + headroom : null };
}

export type DiskTrend = {
  /** Free space gained (positive) or lost (negative) over the span. */
  changeGb: number;
  spanMs: number;
  /** At that rate, when free space reaches the reserve; null while it does not fall, or without a reserve. */
  reserveInMs: number | null;
};

/**
 * How free disk moved over the last day of the samples (all of them on the 1 hour range): the lowest free figure of
 * the first bucket against the last. Null under 6 hours of samples, which says too little of a day's rate.
 */
export function diskTrend(samples: readonly MachineSample[], disk: MachineDetail["disk"]): DiskTrend | null {
  const points = samples
    .map((sample) => ({ at: Date.parse(sample.at), value: figure(sample, "disk_free_gb_min") }))
    .filter((point): point is { at: number; value: number } => point.value !== null && Number.isFinite(point.at));
  const last = points.at(-1);
  if (!last) return null;
  const first = points.find((point) => point.at >= last.at - DAY_MS);
  if (!first || last.at - first.at < 6 * HOUR_MS) return null;
  const spanMs = last.at - first.at;
  const changeGb = last.value - first.value;
  const reserve = disk?.reserve_gb;
  const free = typeof disk?.free_gb === "number" ? disk.free_gb : last.value;
  const falling = changeGb < 0 && typeof reserve === "number" && free > reserve;
  return { changeGb, spanMs, reserveInMs: falling ? ((free - reserve) / -changeGb) * spanMs : null };
}

// Runtimes and logins, daemons.

export type LoginRow = { runtime: string; ok: number; leased: number; signedOut: number; unknown: number; total: number };

/**
 * One row a runtime: how many workers said each state of its login. `ok` is signed in, `leased` runs on the hub's
 * lease, `unauthorized` and `missing` are signed out, anything else is unknown. Runtimes in a stable order.
 */
export function loginRows(logins: readonly MachineLoginCount[]): LoginRow[] {
  const rows = new Map<string, LoginRow>();
  for (const { runtime, state, workers } of logins) {
    const row = rows.get(runtime) ?? { runtime, ok: 0, leased: 0, signedOut: 0, unknown: 0, total: 0 };
    if (state === "ok") row.ok += workers;
    else if (state === "leased") row.leased += workers;
    else if (state === "unauthorized" || state === "missing") row.signedOut += workers;
    else row.unknown += workers;
    row.total += workers;
    rows.set(runtime, row);
  }
  return [...rows.values()].sort((a, b) => a.runtime.localeCompare(b.runtime));
}

// What the header's actions reach.

/** The workers Drain all drains: not revoked, not drained yet, the visitor's own (any for a hub admin). */
export function drainableWorkers(workers: readonly Worker[], viewer: { login: string; admin: boolean } | null): Worker[] {
  if (!viewer) return [];
  return workers.filter(
    (worker) => worker.status !== "revoked" && worker.drained_at === null && (viewer.admin || worker.owner === viewer.login),
  );
}

/** The workers Update all now asks: the visitor's own, not revoked, whose update the hub would take (`updatable`). */
export function updatableWorkers(
  workers: readonly Worker[],
  viewer: { login: string } | null,
  updatable: (worker: Worker) => boolean,
): Worker[] {
  if (!viewer) return [];
  return workers.filter((worker) => worker.status !== "revoked" && worker.owner === viewer.login && updatable(worker));
}

/** The workers of the page's table: those that hold runs first, then by name. */
export function machineWorkerOrder(workers: readonly Worker[]): Worker[] {
  return [...workers].sort((a, b) => b.held_runs - a.held_runs || a.name.localeCompare(b.name));
}
