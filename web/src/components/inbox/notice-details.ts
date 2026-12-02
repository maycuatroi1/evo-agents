import type { Notification } from "./queries";

/** What a notice's `details` say, read as values of the right shape only (re-exported by `model.ts`). */

const COMMIT = /^[0-9a-f]{7,64}$/i;

export type NoticeFacts = { repo: string | null; branch: string | null; commits: string[] };

/** A notice's repo, branch and commits from its `details`, keeping only values of the right shape. */
export function noticeFacts(details: Notification["details"]): NoticeFacts {
  const text = (value: unknown) => (typeof value === "string" && value.trim() !== "" ? value : null);
  const commits = Array.isArray(details?.commits)
    ? details.commits.filter((commit): commit is string => typeof commit === "string" && COMMIT.test(commit))
    : [];
  return { repo: text(details?.repo), branch: text(details?.branch), commits };
}

export type PluginFacts = { plugin: string | null; topic: string | null };

/** The plugin that sent a notice and its topic, from `details`, keeping only text. */
export function pluginFacts(details: Notification["details"]): PluginFacts {
  const text = (value: unknown) => (typeof value === "string" && value.trim() !== "" ? value : null);
  return { plugin: text(details?.plugin), topic: text(details?.topic) };
}

export type MachineFacts = {
  hostname: string | null;
  state: "no_runs_disk" | "offline" | "held_memory" | "quarantined" | null;
  workers: number;
  lastHeartbeatAt: string | null;
  freeGb: number | null;
  reserveGb: number | null;
  roomMb: number | null;
  quarantinedUntil: string | null;
  lostRuns: number | null;
};

const MACHINE_STATES = ["no_runs_disk", "offline", "held_memory", "quarantined"] as const;

/** The machine a `machine_stopped` notice names, why it takes no run and its figures, from `details`. */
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
    roomMb: figure(details?.room_mb),
    quarantinedUntil: text(details?.quarantined_until),
    lostRuns: figure(details?.lost_runs),
  };
}
