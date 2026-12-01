import type { Machine, MachineDetail, Machines, Worker } from "@/components/workers/queries";

/** A machine as GET /v1/machines gives it: healthy and idle, 16 cores, 32 GB of memory, 231 GB of disk. */
export function machine(overrides: Partial<Machine> = {}): Machine {
  return {
    key: "m-0123456789abcdef",
    hostname: "lumen-01",
    os: "linux",
    arch: "x86_64",
    owners: ["octo"],
    worker_counts: { online: 1, draining: 0, offline: 0, total: 1 },
    slots: { held: 0, total: 4 },
    cpu: { cores: 16, load1: 2.8, load5: 3.1, load15: 3.0, pressure_pct: 4, pct: 19.4 },
    memory: { total_mb: 32768, available_mb: 10854, room_mb: 9000, stall_pct: 0, held: false, held_since: null, used_pct: 66.9 },
    disk: { free_gb: 138.1, total_gb: 231, reserve_gb: 20, band: "ok" },
    last_heartbeat_at: "2026-12-01T10:00:00Z",
    versions: ["0.77.6"],
    states: [],
    needs_you: false,
    ...overrides,
  };
}

/** `machines.NEEDS_YOU` of the hub: the states a person acts on. */
const NEEDS_YOU = ["offline_long", "offline", "no_runs_disk", "held_memory", "not_ready", "disk_low_soon"];

export function machines(list: Machine[], needs: Partial<Machines["needs_you"]> = {}): Machines {
  return {
    machines: list,
    needs_you: {
      machines: list.filter((m) => m.needs_you).map((m) => ({ key: m.key, states: m.states.filter((s) => NEEDS_YOU.includes(s)) })),
      workers: [],
      ...needs,
    },
  };
}

/** A worker on a machine, online and idle. */
export function machineWorker(overrides: Partial<Worker> = {}): Worker {
  return {
    id: 1,
    name: "lumen-01",
    owner: "octo",
    status: "online",
    hostname: "lumen-01",
    machine: "m-0123456789abcdef",
    os: "linux",
    arch: "x86_64",
    agent_version: "0.77.6",
    agent_commit: null,
    slots: 4,
    labels: [],
    auto_labels: [],
    taints: [],
    ready: true,
    plugins: [],
    version_locked: false,
    shared: false,
    self_update: null,
    update_now: null,
    nightly: null,
    projects: ["northwind"],
    runtimes: { "claude-code": true },
    checkouts: {},
    free_slots: 4,
    allow_web_terminal: false,
    dispatch_from: "any",
    held_runs: 0,
    created_at: "2026-11-01T00:00:00Z",
    last_heartbeat_at: "2026-12-01T10:00:00Z",
    drained_at: null,
    revoked_at: null,
    ...overrides,
  } as Worker;
}

type Sample = MachineDetail["samples"][number];

/** A bucket of samples as GET /v1/machines/{key} gives it, `minutesAgo` before 2026-12-01T10:00Z. */
export function machineSample(minutesAgo: number, overrides: Partial<Sample> = {}): Sample {
  return {
    at: new Date(Date.parse("2026-12-01T10:00:00Z") - minutesAgo * 60_000).toISOString(),
    minutes: 5,
    heartbeats: 20,
    workers: 1,
    cpu_pct: 19,
    cpu_pct_max: 25,
    pressure_pct: 4,
    memory_used_pct: 67,
    memory_used_pct_max: 70,
    stall_pct_max: 0,
    disk_free_gb_min: 138,
    ...overrides,
  };
}

/**
 * One machine as GET /v1/machines/{key} gives it over 24 hours: `machine()` with its workers, samples every 5 minutes
 * and a heartbeat whose 96 bars all received, the last minute at 10:00.
 */
export function machineDetail(overrides: Partial<MachineDetail> = {}): MachineDetail {
  const until = Date.parse("2026-12-01T10:01:00Z");
  const since = until - 24 * 3_600_000;
  return {
    ...machine(),
    range: "24h",
    bucket_minutes: 5,
    samples: Array.from({ length: 288 }, (_, index) => machineSample((287 - index) * 5)),
    workers: [machineWorker()],
    logins: [{ runtime: "claude-code", state: "ok", workers: 1 }],
    daemons: [{ agent_version: "0.77.6", agent_commit: null, workers: 1 }],
    heartbeat: {
      since: new Date(since).toISOString(),
      until: new Date(until).toISOString(),
      received: 1440,
      missed: 0,
      bars: Array.from({ length: 96 }, (_, index) => ({ at: new Date(since + index * 900_000).toISOString(), received: 15, missed: 0 })),
      gaps: [],
      gap_count: 0,
    },
    ...overrides,
  };
}
