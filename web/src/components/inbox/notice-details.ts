import type { Notification } from "./queries";

const COMMIT = /^[0-9a-f]{7,64}$/i;

export type NoticeFacts = { repo: string | null; branch: string | null; commits: string[] };

export function noticeFacts(details: Notification["details"]): NoticeFacts {
  const text = (value: unknown) => (typeof value === "string" && value.trim() !== "" ? value : null);
  const commits = Array.isArray(details?.commits)
    ? details.commits.filter((commit): commit is string => typeof commit === "string" && COMMIT.test(commit))
    : [];
  return { repo: text(details?.repo), branch: text(details?.branch), commits };
}

export type PluginFacts = { plugin: string | null; topic: string | null };

export function pluginFacts(details: Notification["details"]): PluginFacts {
  const text = (value: unknown) => (typeof value === "string" && value.trim() !== "" ? value : null);
  return { plugin: text(details?.plugin), topic: text(details?.topic) };
}

export type MachineFacts = {
  hostname: string | null;
  state: "no_runs_disk" | "offline" | "held_memory" | "quarantined" | "recovered" | null;
  workers: number;
  lastHeartbeatAt: string | null;
  freeGb: number | null;
  reserveGb: number | null;
  blockedWorkers: number | null;
  liveWorkers: number | null;
  resumeGb: number | null;
  blockedBy: "reserve" | "resume" | null;
  roomMb: number | null;
  quarantinedUntil: string | null;
  lostRuns: number | null;
};

const MACHINE_STATES = ["no_runs_disk", "offline", "held_memory", "quarantined", "recovered"] as const;

export function machineFacts(details: Notification["details"]): MachineFacts {
  const text = (value: unknown) => (typeof value === "string" && value.trim() !== "" ? value : null);
  const figure = (value: unknown) => (typeof value === "number" && Number.isFinite(value) ? value : null);
  const state = MACHINE_STATES.find((known) => known === details?.state) ?? null;
  return {
    hostname: text(details?.hostname) ?? text(details?.machine),
    state,
    workers: Array.isArray(details?.worker_ids) ? details.worker_ids.length : 0,
    lastHeartbeatAt: text(details?.last_heartbeat_at),
    freeGb: figure(details?.free_gb),
    reserveGb: figure(details?.reserve_gb),
    blockedWorkers: figure(details?.blocked_workers),
    liveWorkers: figure(details?.live_workers),
    resumeGb: figure(details?.resume_gb),
    blockedBy: details?.blocked_by === "reserve" || details?.blocked_by === "resume" ? details.blocked_by : null,
    roomMb: figure(details?.room_mb),
    quarantinedUntil: text(details?.quarantined_until),
    lostRuns: figure(details?.lost_runs),
  };
}
