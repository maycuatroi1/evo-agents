import { describe, expect, it } from "vitest";

import { machineSample, machineWorker } from "@/test/fixtures/machines";

import {
  chartPeak,
  chartPoints,
  chartSpan,
  diskLines,
  diskTrend,
  drainableWorkers,
  heldBackInRange,
  loginRows,
  machineWorkerOrder,
  rangeTicks,
  readRange,
  updatableWorkers,
} from "./machine-page";
import { offersCleanup } from "./machines";

const DISK = { free_gb: 28, total_gb: 482, reserve_gb: 20, headroom_gb: 5, band: "ok" };

describe("machine page model", () => {
  it("reads the range from the URL, 24 hours unless it says 1h or 7d", () => {
    expect(readRange(new URLSearchParams(""))).toBe("24h");
    expect(readRange(new URLSearchParams("range=7d"))).toBe("7d");
    expect(readRange(new URLSearchParams("range=1h"))).toBe("1h");
    expect(readRange(new URLSearchParams("range=2d"))).toBe("24h");
    expect(rangeTicks("24h").map((tick) => tick.ago)).toEqual([24, 18, 12, 6, 0]);
    expect(rangeTicks("7d")[0]).toEqual({ ago: 7, unit: "days" });
  });

  it("breaks a chart's line where the hub has no bucket, and finds the peak and the lowest free disk", () => {
    const samples = [
      machineSample(30, { cpu_pct: 10, cpu_pct_max: 20, disk_free_gb_min: 40 }),
      machineSample(25, { cpu_pct: 50, cpu_pct_max: 71, disk_free_gb_min: 31 }),
      // 20, 15 and 10 minutes ago: no sample (the machine was off).
      machineSample(5, { cpu_pct: 15, cpu_pct_max: 18, disk_free_gb_min: 35 }),
    ];
    const points = chartPoints(samples, "cpu", 5);
    expect(points.map((point) => point.value)).toEqual([10, 50, null, 15]);
    expect(chartSpan(points)).toEqual({ min: 10, max: 50 });
    expect(chartPeak(samples, "cpu")).toEqual({ value: 71, at: Date.parse(samples[1].at) });
    expect(chartPeak(samples, "disk")?.value).toBe(31);
    expect(chartPeak([], "memory")).toBeNull();
  });

  it("says its daemon held runs back only at a stall of 10% or more in some bucket", () => {
    expect(heldBackInRange([machineSample(5, { stall_pct_max: 9.9 })])).toBe(false);
    expect(heldBackInRange([machineSample(5), machineSample(0, { stall_pct_max: 12 })])).toBe(true);
  });

  it("draws the disk's lines where the hub says low soon and no runs, and where runs come back", () => {
    expect(diskLines(DISK)).toEqual({ reserveGb: 20, lowSoonGb: 30, resumeGb: 25 });
    expect(diskLines({ ...DISK, headroom_gb: null })?.resumeGb).toBeNull();
    expect(diskLines({ free_gb: 50 })).toBeNull();
    expect(diskLines(null)).toBeNull();
  });

  it("reads the last day's disk trend and when free space reaches the reserve at that rate", () => {
    const samples = [machineSample(24 * 60, { disk_free_gb_min: 31 }), machineSample(0, { disk_free_gb_min: 28 })];
    const trend = diskTrend(samples, DISK)!;
    expect(trend.changeGb).toBe(-3);
    // 8 GB above the reserve at 3 GB a day: about 2.7 days.
    expect(trend.reserveInMs! / 86_400_000).toBeCloseTo(8 / 3, 5);
    expect(diskTrend([machineSample(120), machineSample(0)], DISK)).toBeNull(); // under 6 hours says too little
    expect(diskTrend([machineSample(24 * 60, { disk_free_gb_min: 20 }), machineSample(0, { disk_free_gb_min: 28 })], DISK)?.reserveInMs).toBeNull();
  });

  it("offers the cleanup command unless Docker says it keeps nothing unused", () => {
    expect(offersCleanup(DISK)).toBe(true); // an older daemon does not say
    expect(offersCleanup({ ...DISK, engine_unused_gb: 47.1 })).toBe(true);
    expect(offersCleanup({ ...DISK, engine_unused_gb: 0 })).toBe(false);
  });

  it("counts the logins of each runtime: signed in, on the hub's lease, signed out, unknown", () => {
    const rows = loginRows([
      { runtime: "codex", state: "missing", workers: 2 },
      { runtime: "claude-code", state: "ok", workers: 16 },
      { runtime: "claude-code", state: "unauthorized", workers: 3 },
      { runtime: "claude-code", state: "leased", workers: 9 },
      { runtime: "claude-code", state: "unknown", workers: 1 },
    ]);
    expect(rows.map((row) => row.runtime)).toEqual(["claude-code", "codex"]);
    expect(rows[0]).toEqual({ runtime: "claude-code", ok: 16, leased: 9, signedOut: 3, unknown: 1, total: 29 });
    expect(rows[1]).toMatchObject({ signedOut: 2, total: 2 });
  });

  it("drains and updates only the workers the visitor may change", () => {
    const mine = machineWorker({ id: 1, name: "lumen-a", owner: "octo" });
    const drained = machineWorker({ id: 2, name: "lumen-b", owner: "octo", drained_at: "2026-12-01T09:00:00Z" });
    const theirs = machineWorker({ id: 3, name: "lumen-c", owner: "hubot", held_runs: 2 });
    const revoked = machineWorker({ id: 4, name: "lumen-d", owner: "octo", status: "revoked" });
    const all = [mine, drained, theirs, revoked];
    expect(drainableWorkers(all, { login: "octo", admin: false }).map((w) => w.id)).toEqual([1]);
    expect(drainableWorkers(all, { login: "root", admin: true }).map((w) => w.id)).toEqual([1, 3]);
    expect(drainableWorkers(all, null)).toEqual([]);
    expect(updatableWorkers(all, { login: "octo" }, (worker) => worker.id !== 2).map((w) => w.id)).toEqual([1]);
    expect(machineWorkerOrder(all).map((w) => w.id)).toEqual([3, 1, 2, 4]);
  });
});
