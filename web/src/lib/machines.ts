import type { components } from "@/lib/api/schema";

type Schemas = components["schemas"];
export type Machine = Schemas["Machine"];
export type Machines = Schemas["Machines"];
export type MachineState = Machine["states"][number];
export type MachineWorkerNeed = Schemas["MachineWorkerNeed"];
type Worker = Schemas["Worker"];

/**
 * How the web reads the machines of GET /v1/machines (docs/workers.md, Machines): which states a row shows, what its
 * meters say, what Needs you lists and does, the metric strip, the fleet line, and the filters of the Machines view.
 * The hub computes the states (`machines.py`); the web only orders, words and draws them. Pure functions, shared by the
 * Workers page, the sidebar, Home and their tests.
 */

/** The states in which a machine cannot be reached: its figures are as old as its last heartbeat. */
const UNREACHED: readonly MachineState[] = ["offline_long", "offline", "never_connected"];
/** The states of its disk: free space under the reserve (no runs), or under 1.5 times it. */
const DISK_STATES: readonly MachineState[] = ["no_runs_disk", "disk_low_soon"];
/** At most this many pills on a row; the rest are "+N". */
export const MAX_PILLS = 2;

export function isReached(machine: Pick<Machine, "states">): boolean {
  return !machine.states.some((state) => UNREACHED.includes(state));
}

/**
 * The pills of a row, in the hub's order: none for a healthy machine (a screen reader still hears "Healthy, idle"),
 * the first MAX_PILLS states, and how many more there are.
 */
export function machinePills(machine: Pick<Machine, "states">): { shown: MachineState[]; more: number } {
  return { shown: machine.states.slice(0, MAX_PILLS), more: Math.max(machine.states.length - MAX_PILLS, 0) };
}

// The meters: the figure first, the bar a hint. Grey while fine, amber with words once a person is needed.

export type MeterLook = "quiet" | "warning";

export type CpuMeter = { pct: number; load5: number | null; cores: number | null; pressure: number | null; look: MeterLook };
export type MemoryMeter = { pct: number; usedGb: number | null; totalGb: number | null; stall: number | null; look: MeterLook };
export type DiskMeter = {
  freeGb: number;
  totalGb: number | null;
  reserveGb: number | null;
  /** The bar: the share of the drive in use. */
  usedPct: number | null;
  /** The tick: where free space falls under the reserve, as a share of the drive; null without a total or reserve. */
  reservePct: number | null;
  /** Under the reserve: the hub gives its workers no run. */
  noRuns: boolean;
  look: MeterLook;
};

/** Whether the row says its figures: "offline" (they are stale), "none" (its daemons send no health), or "report". */
export function machineReport(machine: Pick<Machine, "states" | "cpu" | "memory" | "disk">): "offline" | "none" | "report" {
  if (!isReached(machine)) return "offline";
  return machine.cpu || machine.memory || machine.disk ? "report" : "none";
}

const clampPct = (value: number) => Math.min(Math.max(value, 0), 100);
const gb = (mb: number | null | undefined) => (typeof mb === "number" ? mb / 1024 : null);

export function cpuMeter(machine: Pick<Machine, "states" | "cpu">): CpuMeter | null {
  const pct = machine.cpu?.pct;
  if (typeof pct !== "number") return null;
  const saturated = machine.states.includes("cpu_saturated");
  return {
    pct: clampPct(pct),
    load5: machine.cpu?.load5 ?? null,
    cores: machine.cpu?.cores ?? null,
    pressure: saturated ? (machine.cpu?.pressure_pct ?? null) : null,
    look: saturated ? "warning" : "quiet",
  };
}

export function memoryMeter(machine: Pick<Machine, "states" | "memory">): MemoryMeter | null {
  const memory = machine.memory;
  const pct = memory?.used_pct;
  if (!memory || typeof pct !== "number") return null;
  // Amber only while its daemon holds runs back: a full bar with no stall stays grey.
  const held = machine.states.includes("held_memory") || memory.held === true;
  const total = gb(memory.total_mb);
  const available = gb(memory.available_mb);
  return {
    pct: clampPct(pct),
    usedGb: total !== null && available !== null ? Math.max(total - available, 0) : null,
    totalGb: total,
    stall: held ? (memory.stall_pct ?? null) : null,
    look: held ? "warning" : "quiet",
  };
}

export function diskMeter(machine: Pick<Machine, "states" | "disk">): DiskMeter | null {
  const disk = machine.disk;
  const free = disk?.free_gb;
  if (!disk || typeof free !== "number") return null;
  const total = typeof disk.total_gb === "number" && disk.total_gb > 0 ? disk.total_gb : null;
  const reserve = typeof disk.reserve_gb === "number" ? disk.reserve_gb : null;
  const noRuns = machine.states.includes("no_runs_disk");
  return {
    freeGb: free,
    totalGb: total,
    reserveGb: reserve,
    usedPct: total === null ? null : clampPct((100 * (total - free)) / total),
    reservePct: total === null || reserve === null ? null : clampPct((100 * (total - reserve)) / total),
    noRuns,
    look: machine.states.some((state) => DISK_STATES.includes(state)) ? "warning" : "quiet",
  };
}

export function slotsPct(machine: Pick<Machine, "slots">): number {
  return machine.slots.total > 0 ? clampPct((100 * machine.slots.held) / machine.slots.total) : 0;
}

// Needs you: one item per machine in a state a person acts on, then each worker that cannot update itself.

/** What an item offers: copy the command that frees disk, revoke a machine silent for 7 days, or open its page. */
export type NeedAction = "cleanup" | "revoke" | "open-machine" | "open-worker";

export type NeedItem =
  | { kind: "machine"; key: string; machine: Machine; state: MachineState; action: NeedAction; workers: number }
  | { kind: "worker"; key: string; need: MachineWorkerNeed; worker: Worker | null; hostname: string; action: NeedAction };

/**
 * The command the cleanup action copies, run on the machine itself: every image no container uses that was created more
 * than 3 days ago (`until` filters on the image's creation time).
 */
export const CLEANUP_COMMAND = "docker image prune --all --filter until=72h";

/**
 * The workers of a machine the visitor may revoke: not revoked yet, and theirs, or any for a hub admin. The hub answers
 * 404 to anyone else, and a machine can list workers only shared with the visitor.
 */
export function revocableWorkers(workers: readonly Worker[], viewer: { login: string; admin: boolean } | null): Worker[] {
  if (!viewer) return [];
  return workers.filter((worker) => worker.status !== "revoked" && (viewer.admin || worker.owner === viewer.login));
}

/** What Docker keeps that no container uses, which the cleanup command frees; null when its daemon does not say. */
export function dockerUnusedGb(disk: Machine["disk"]): number | null {
  const unused = disk?.engine_unused_gb;
  return typeof unused === "number" && Number.isFinite(unused) ? unused : null;
}

/**
 * Whether the cleanup command is worth offering: Docker keeps space no container uses, or its daemon does not say (an
 * older daemon, a machine without Docker reports nothing). 0 GB unused leaves nothing for it to free.
 */
export function offersCleanup(disk: Machine["disk"]): boolean {
  const unused = dockerUnusedGb(disk);
  return unused === null || unused >= 0.1;
}

function needAction(machine: Machine, state: MachineState): NeedAction {
  if (DISK_STATES.includes(state)) return offersCleanup(machine.disk) ? "cleanup" : "open-machine";
  if (state === "offline_long") return "revoke";
  return "open-machine";
}

export function needItems(data: Machines, workers: readonly Worker[] = []): NeedItem[] {
  const byKey = new Map(data.machines.map((machine) => [machine.key, machine]));
  const byId = new Map(workers.map((worker) => [worker.id, worker]));
  const items: NeedItem[] = [];
  for (const need of data.needs_you.machines) {
    const machine = byKey.get(need.key);
    const state = need.states[0];
    if (!machine || !state) continue;
    items.push({
      kind: "machine",
      key: `machine:${need.key}`,
      machine,
      state,
      action: needAction(machine, state),
      workers: machine.worker_counts.total,
    });
  }
  for (const need of data.needs_you.workers) {
    items.push({
      kind: "worker",
      key: `worker:${need.id}`,
      need,
      worker: byId.get(need.id) ?? null,
      hostname: byKey.get(need.machine)?.hostname ?? need.machine,
      action: "open-worker",
    });
  }
  return items;
}

// The metric strip of the Machines view.

export type MachineMetrics = {
  total: number;
  online: number;
  /** The machine silent longest, when one is offline. */
  offline: number;
  longestOffline: Machine | null;
  held: number;
  slots: number;
  /** The machines that hold a run, most runs first. */
  busy: Machine[];
  lowestDisk: { machine: Machine; meter: DiskMeter } | null;
  mostMemory: { machine: Machine; meter: MemoryMeter } | null;
};

export function machineMetrics(machines: readonly Machine[]): MachineMetrics {
  let online = 0;
  let held = 0;
  let slots = 0;
  let longestOffline: Machine | null = null;
  let lowestDisk: MachineMetrics["lowestDisk"] = null;
  let mostMemory: MachineMetrics["mostMemory"] = null;
  for (const machine of machines) {
    if (isReached(machine)) {
      online += 1;
      const disk = diskMeter(machine);
      if (disk && (!lowestDisk || disk.freeGb < lowestDisk.meter.freeGb)) lowestDisk = { machine, meter: disk };
      const memory = memoryMeter(machine);
      if (memory && (!mostMemory || memory.pct > mostMemory.meter.pct)) mostMemory = { machine, meter: memory };
    } else if (
      !longestOffline ||
      (machine.last_heartbeat_at ?? "") < (longestOffline.last_heartbeat_at ?? "")
    ) {
      longestOffline = machine;
    }
    held += machine.slots.held;
    slots += machine.slots.total;
  }
  const busy = machines.filter((machine) => machine.slots.held > 0).sort((a, b) => b.slots.held - a.slots.held);
  return { total: machines.length, online, offline: machines.length - online, longestOffline, held, slots, busy, lowestDisk, mostMemory };
}

// The fleet line of the sidebar and its dot.

export type FleetLook = "attention" | "running" | "danger" | "none";
export type MachineFleet = { total: number; online: number; needYou: number; runs: number };

export function machineFleet(data: Pick<Machines, "machines">): MachineFleet {
  const fleet: MachineFleet = { total: 0, online: 0, needYou: 0, runs: 0 };
  for (const machine of data.machines) {
    fleet.total += 1;
    if (isReached(machine)) fleet.online += 1;
    if (machine.needs_you) fleet.needYou += 1;
    fleet.runs += machine.slots.held;
  }
  return fleet;
}

/**
 * The fleet line's dot: none while every machine is fine and idle, cobalt counting live runs, amber when a machine
 * needs a person, red when none of them can be reached.
 */
export function fleetLook(fleet: MachineFleet): FleetLook {
  if (fleet.total > 0 && fleet.online === 0) return "danger";
  if (fleet.needYou > 0) return "attention";
  return fleet.runs > 0 ? "running" : "none";
}

// The Machines view's filters and search, kept in the URL with the view itself.

export const PAGE_VIEWS = ["machines", "workers"] as const;
export type PageView = (typeof PAGE_VIEWS)[number];
export const MACHINE_FACETS = ["needs_you", "busy", "offline"] as const;
export type MachineFacet = (typeof MACHINE_FACETS)[number];

/** The page's view: Machines unless the URL says `?view=workers`. */
export function readView(source: { get(name: string): string | null }): PageView {
  return source.get("view") === "workers" ? "workers" : "machines";
}

export function readMachineFacet(source: { get(name: string): string | null }): MachineFacet | null {
  const value = source.get("state");
  return (MACHINE_FACETS as readonly string[]).includes(value ?? "") ? (value as MachineFacet) : null;
}

export function inMachineFacet(machine: Machine, facet: MachineFacet | null): boolean {
  if (facet === null) return true;
  if (facet === "needs_you") return machine.needs_you;
  if (facet === "busy") return machine.slots.held > 0;
  return !isReached(machine);
}

export function countMachineFacets(machines: readonly Machine[]): Record<MachineFacet, number> {
  const counts: Record<MachineFacet, number> = { needs_you: 0, busy: 0, offline: 0 };
  for (const machine of machines) for (const facet of MACHINE_FACETS) if (inMachineFacet(machine, facet)) counts[facet] += 1;
  return counts;
}

/** Each machine's workers that are not revoked, by its key, in the order of the list given. */
export function workersByMachine(workers: readonly Worker[]): Map<string, Worker[]> {
  const groups = new Map<string, Worker[]>();
  for (const worker of workers) {
    if (worker.status === "revoked") continue;
    const group = groups.get(worker.machine);
    if (group) group.push(worker);
    else groups.set(worker.machine, [worker]);
  }
  return groups;
}

/** Whether a machine matches the search: its hostname, key, owners, system, or a name or label of its workers. */
export function matchesMachine(machine: Machine, workers: readonly Worker[], text: string): boolean {
  const haystack = [
    machine.hostname,
    machine.key,
    machine.os,
    machine.arch,
    ...machine.owners,
    ...workers.flatMap((worker) => [worker.name, ...worker.labels]),
  ]
    .join(" ")
    .toLocaleLowerCase();
  return text
    .toLocaleLowerCase()
    .split(/\s+/)
    .filter(Boolean)
    .every((word) => haystack.includes(word));
}

/** Home's Fleet card: the machines the visitor's own workers run on, in the hub's order. */
export function myMachines(machines: readonly Machine[], viewer: string | null): Machine[] {
  return viewer === null ? [] : machines.filter((machine) => machine.owners.includes(viewer));
}
