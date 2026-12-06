import type { components } from "@/lib/api/schema";

type Schemas = components["schemas"];
export type MachineDetail = Schemas["MachineDetail"];
export type MachineSample = Schemas["MachineSample"];
export type MachineLoginCount = Schemas["MachineLoginCount"];
type Worker = Schemas["Worker"];

export const MACHINE_RANGES = ["1h", "24h", "7d"] as const;
export type MachineRange = (typeof MACHINE_RANGES)[number];
export const DEFAULT_RANGE: MachineRange = "24h";

export function readRange(source: { get(name: string): string | null }): MachineRange {
  const value = source.get("range");
  return (MACHINE_RANGES as readonly string[]).includes(value ?? "") ? (value as MachineRange) : DEFAULT_RANGE;
}

const HOUR_MS = 3_600_000;
const DAY_MS = 24 * HOUR_MS;
export const RANGE_MS: Record<MachineRange, number> = { "1h": HOUR_MS, "24h": DAY_MS, "7d": 7 * DAY_MS };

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

export function chartSpan(points: readonly ChartPoint[]): { min: number; max: number } | null {
  const values = points.map((point) => point.value).filter((value): value is number => value !== null);
  return values.length === 0 ? null : { min: Math.min(...values), max: Math.max(...values) };
}

export const MEMORY_STALL_MAX = 10;

export function heldBackInRange(samples: readonly MachineSample[]): boolean {
  return samples.some((sample) => (figure(sample, "stall_pct_max") ?? 0) >= MEMORY_STALL_MAX);
}

export const CPU_SATURATED_LINE = 90;

// The disk: its thresholds, its trend and the note over the page.

export const LOW_SOON_FACTOR = 1.5;

export type DiskLines = { reserveGb: number; lowSoonGb: number; resumeGb: number | null };

export function diskLines(disk: MachineDetail["disk"]): DiskLines | null {
  const reserve = disk?.reserve_gb;
  if (typeof reserve !== "number" || reserve <= 0) return null;
  const headroom = disk?.headroom_gb;
  return { reserveGb: reserve, lowSoonGb: reserve * LOW_SOON_FACTOR, resumeGb: typeof headroom === "number" ? reserve + headroom : null };
}

export type DiskTrend = {
  changeGb: number;
  spanMs: number;
  reserveInMs: number | null;
};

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

export function drainableWorkers(workers: readonly Worker[], viewer: { login: string; admin: boolean } | null): Worker[] {
  if (!viewer) return [];
  return workers.filter(
    (worker) => worker.status !== "revoked" && worker.drained_at === null && (viewer.admin || worker.owner === viewer.login),
  );
}

export function updatableWorkers(
  workers: readonly Worker[],
  viewer: { login: string } | null,
  updatable: (worker: Worker) => boolean,
): Worker[] {
  if (!viewer) return [];
  return workers.filter((worker) => worker.status !== "revoked" && worker.owner === viewer.login && updatable(worker));
}

export function machineWorkerOrder(workers: readonly Worker[]): Worker[] {
  return [...workers].sort((a, b) => b.held_runs - a.held_runs || a.name.localeCompare(b.name));
}
