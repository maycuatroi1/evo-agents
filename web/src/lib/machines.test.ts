import { describe, expect, it } from "vitest";

import { machine, machines, machineWorker } from "@/test/fixtures/machines";

import {
  countMachineFacets,
  cpuMeter,
  diskMeter,
  fleetLook,
  machineFleet,
  machineMetrics,
  machinePills,
  machineReport,
  matchesMachine,
  memoryMeter,
  myMachines,
  needItems,
  readMachineFacet,
  readView,
  workersByMachine,
} from "./machines";

const params = (text: string) => new URLSearchParams(text);

describe("machines view: states", () => {
  it("gives a healthy, idle machine no pill and shows at most two with the rest counted", () => {
    expect(machinePills(machine())).toEqual({ shown: [], more: 0 });
    expect(machinePills(machine({ states: ["busy"] }))).toEqual({ shown: ["busy"], more: 0 });
    expect(machinePills(machine({ states: ["no_runs_disk", "held_memory", "cpu_saturated", "busy"] }))).toEqual({
      shown: ["no_runs_disk", "held_memory"],
      more: 2,
    });
  });

  it("says no figures for a machine it cannot reach, nor for daemons that send no health", () => {
    expect(machineReport(machine())).toBe("report");
    expect(machineReport(machine({ states: ["offline"] }))).toBe("offline");
    expect(machineReport(machine({ states: ["offline_long"] }))).toBe("offline");
    expect(machineReport(machine({ states: ["never_connected"], cpu: null, memory: null, disk: null }))).toBe("offline");
    expect(machineReport(machine({ cpu: null, memory: null, disk: null }))).toBe("none");
  });

  it("filters by facet and reads the view and the facet from the URL", () => {
    const list = [
      machine({ key: "a", states: ["disk_low_soon", "busy"], needs_you: true, slots: { held: 1, total: 4 } }),
      machine({ key: "b", states: ["offline_long"], needs_you: true }),
      machine({ key: "c" }),
    ];
    expect(countMachineFacets(list)).toEqual({ needs_you: 2, busy: 1, offline: 1 });
    expect(readView(params(""))).toBe("machines");
    expect(readView(params("view=workers"))).toBe("workers");
    expect(readView(params("view=other"))).toBe("machines");
    expect(readMachineFacet(params("state=busy"))).toBe("busy");
    expect(readMachineFacet(params("state=idle"))).toBeNull();
  });

  it("searches a machine by hostname, owner or the names and labels of its workers", () => {
    const m = machine();
    const workers = [machineWorker({ name: "lumen-agent-7", labels: ["gpu"] })];
    expect(matchesMachine(m, workers, "LUMEN-01")).toBe(true);
    expect(matchesMachine(m, workers, "octo gpu")).toBe(true);
    expect(matchesMachine(m, workers, "agent-7")).toBe(true);
    expect(matchesMachine(m, workers, "northwind-db")).toBe(false);
  });

  it("groups the workers that are not revoked by machine, and Home keeps the visitor's machines", () => {
    const groups = workersByMachine([
      machineWorker({ id: 1 }),
      machineWorker({ id: 2, machine: "lumen-02" }),
      machineWorker({ id: 3, status: "revoked" }),
    ]);
    expect([...groups.keys()]).toEqual(["m-0123456789abcdef", "lumen-02"]);
    expect(groups.get("m-0123456789abcdef")!.map((w) => w.id)).toEqual([1]);
    const list = [machine({ key: "a", owners: ["octo"] }), machine({ key: "b", owners: ["hubot"] })];
    expect(myMachines(list, "octo").map((m) => m.key)).toEqual(["a"]);
    expect(myMachines(list, null)).toEqual([]);
  });
});

describe("machines view: meters", () => {
  it("draws CPU and memory grey while fine, amber with the pressure or stall once a person is needed", () => {
    expect(cpuMeter(machine())).toMatchObject({ pct: 19.4, load5: 3.1, cores: 16, pressure: null, look: "quiet" });
    const saturated = machine({ states: ["cpu_saturated"], cpu: { cores: 16, load5: 15.4, pressure_pct: 62, pct: 96 } });
    expect(cpuMeter(saturated)).toMatchObject({ pct: 96, pressure: 62, look: "warning" });
    expect(cpuMeter(machine({ cpu: null }))).toBeNull();

    const memory = memoryMeter(machine())!;
    expect(memory.look).toBe("quiet");
    expect(memory.totalGb).toBe(32);
    expect(memory.usedGb).toBeCloseTo(21.4, 1);
    // A full bar with no stall stays grey: amber only while its daemon holds runs back.
    expect(memoryMeter(machine({ memory: { total_mb: 8192, available_mb: 100, used_pct: 99, held: false } }))!.look).toBe("quiet");
    const held = machine({ states: ["held_memory"], memory: { total_mb: 32768, available_mb: 2253, used_pct: 93, stall_pct: 14, held: true } });
    expect(memoryMeter(held)).toMatchObject({ pct: 93, stall: 14, look: "warning" });
  });

  it("draws the disk as space used with a tick at the reserve, amber when low soon or under it", () => {
    const fine = diskMeter(machine())!;
    expect(fine.look).toBe("quiet");
    expect(fine.usedPct).toBeCloseTo(40.2, 1);
    expect(fine.reservePct).toBeCloseTo(91.3, 1);
    expect(fine.noRuns).toBe(false);

    const low = diskMeter(machine({ states: ["disk_low_soon"], disk: { free_gb: 28, total_gb: 482, reserve_gb: 20, band: "ok" } }))!;
    expect(low).toMatchObject({ freeGb: 28, look: "warning", noRuns: false });
    expect(low.usedPct).toBeCloseTo(94.2, 1);
    expect(low.reservePct).toBeCloseTo(95.9, 1);

    const stopped = diskMeter(machine({ states: ["no_runs_disk"], disk: { free_gb: 18.2, total_gb: 482, reserve_gb: 20, band: "low" } }))!;
    expect(stopped).toMatchObject({ noRuns: true, look: "warning" });
    // An older daemon that sends no total: the figure, no bar and no tick.
    expect(diskMeter(machine({ disk: { free_gb: 50, reserve_gb: 20 } }))).toMatchObject({ usedPct: null, reservePct: null });
  });
});

describe("machines view: needs you", () => {
  it("lists each machine once with its first state and what to do, then the workers that cannot update", () => {
    const disk = machine({ key: "a", hostname: "lumen-01", states: ["disk_low_soon", "busy"], needs_you: true, worker_counts: { online: 3, draining: 0, offline: 0, total: 3 } });
    const silent = machine({ key: "b", hostname: "lumen-mac", states: ["offline_long"], needs_you: true });
    const held = machine({ key: "c", hostname: "lumen-02", states: ["held_memory", "cpu_saturated"], needs_you: true });
    const calm = machine({ key: "d", hostname: "lumen-03", states: ["cpu_saturated"] });
    const stuck = machineWorker({ id: 9, name: "lumen-upload", machine: "a", agent_version: "0.56.2" });
    const data = machines([disk, silent, held, calm], {
      workers: [{ id: 9, name: "lumen-upload", machine: "a", reason: "self_update_unsupported" }],
    });
    const items = needItems(data, [stuck]);
    expect(items.map((item) => [item.key, item.action])).toEqual([
      ["machine:a", "cleanup"],
      ["machine:b", "revoke"],
      ["machine:c", "open-machine"],
      ["worker:9", "open-worker"],
    ]);
    expect(items[0]).toMatchObject({ state: "disk_low_soon", workers: 3 });
    expect(items[3]).toMatchObject({ hostname: "lumen-01", worker: { agent_version: "0.56.2" } });
  });
});

describe("machines view: metric strip and fleet line", () => {
  const list = [
    machine({ key: "a", hostname: "lumen-01", slots: { held: 1, total: 65 }, states: ["busy"] }),
    machine({ key: "b", hostname: "lumen-vps", states: ["disk_low_soon"], needs_you: true, disk: { free_gb: 14.9, total_gb: 33, reserve_gb: 10 } }),
    machine({ key: "c", hostname: "lumen-02", slots: { held: 1, total: 7 }, states: ["busy"], memory: { total_mb: 8192, available_mb: 2458, used_pct: 70 } }),
    machine({ key: "d", hostname: "lumen-mac", states: ["offline_long"], needs_you: true, last_heartbeat_at: "2026-10-07T00:00:00Z", disk: { free_gb: 1, total_gb: 100, reserve_gb: 20 } }),
  ];

  it("counts machines online, slots in use, the lowest disk and the most memory of those it can reach", () => {
    const metrics = machineMetrics(list);
    expect(metrics).toMatchObject({ total: 4, online: 3, offline: 1, held: 2, slots: 65 + 7 + 4 + 4 });
    expect(metrics.longestOffline?.key).toBe("d");
    expect(metrics.busy.map((m) => m.key)).toEqual(["a", "c"]);
    // The offline machine's 1 GB is as old as its last heartbeat, so it is left out.
    expect(metrics.lowestDisk?.machine.key).toBe("b");
    expect(metrics.lowestDisk?.meter.look).toBe("warning");
    expect(metrics.mostMemory?.machine.key).toBe("c");
  });

  it("gives the fleet line no dot while all is fine, cobalt for runs, amber when one needs you, red when none answers", () => {
    expect(machineFleet({ machines: list })).toEqual({ total: 4, online: 3, needYou: 2, runs: 2 });
    expect(fleetLook({ total: 4, online: 3, needYou: 2, runs: 2 })).toBe("attention");
    expect(fleetLook({ total: 8, online: 8, needYou: 0, runs: 2 })).toBe("running");
    expect(fleetLook({ total: 8, online: 8, needYou: 0, runs: 0 })).toBe("none");
    expect(fleetLook({ total: 2, online: 0, needYou: 2, runs: 0 })).toBe("danger");
    expect(fleetLook({ total: 0, online: 0, needYou: 0, runs: 0 })).toBe("none");
  });
});
