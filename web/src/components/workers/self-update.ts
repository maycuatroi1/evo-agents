import type { Worker } from "./queries";

export type SelfUpdate = NonNullable<Worker["self_update"]>;

export const EVO_AGENTS_REPO = "https://github.com/maycuatroi1/evo-agents";

const OBJECT_NAME = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;

export function commitUrl(sha: string | null | undefined): string | null {
  return sha && OBJECT_NAME.test(sha) ? `${EVO_AGENTS_REPO}/commit/${sha}` : null;
}

export function shortCommit(sha: string): string {
  return sha.slice(0, 7);
}

export const LONG_WAIT_MS = 12 * 60 * 60 * 1000;

export const UPDATE_PROBLEMS = ["failed", "unsupported", "waiting"] as const;
export type UpdateProblem = (typeof UPDATE_PROBLEMS)[number];

type Reported = Pick<Worker, "status" | "version_locked" | "self_update">;

function later(a: string | null | undefined, b: string | null | undefined): boolean {
  if (!a || !b) return false;
  const left = Date.parse(a);
  const right = Date.parse(b);
  return Number.isFinite(left) && Number.isFinite(right) && left > right;
}

function lastUpdateFailed(report: SelfUpdate | null | undefined): boolean {
  return Boolean(report?.error && !(report.state === "current" && later(report.checked_at, report.error_at)));
}

export function waitedMs(report: SelfUpdate, now: number | null): number | null {
  if (report.state !== "waiting" || !report.since || now === null) return null;
  const since = Date.parse(report.since);
  return Number.isFinite(since) ? Math.max(now - since, 0) : null;
}

export function updateProblems(worker: Reported, now: number | null): UpdateProblem[] {
  const report = worker.self_update;
  if (worker.status === "revoked" || worker.version_locked || !report || report.state === "locked") return [];
  const found: UpdateProblem[] = [];
  if (lastUpdateFailed(report)) found.push("failed");
  if (report.state === "unsupported") found.push("unsupported");
  const waited = worker.status === "offline" ? null : waitedMs(report, now);
  if (waited !== null && waited >= LONG_WAIT_MS) found.push("waiting");
  return found;
}

export const UPDATE_STATES = ["none", "locked", "unlocking", "unreported", "current", "waiting", "updating", "unsupported", "other"] as const;
export type UpdateState = (typeof UPDATE_STATES)[number];

const DAEMON_STATES: readonly string[] = ["current", "waiting", "updating", "unsupported"];

export function updateState(worker: Pick<Worker, "version_locked" | "self_update" | "last_heartbeat_at">): UpdateState {
  if (worker.version_locked) return "locked";
  const report = worker.self_update;
  if (!report) return worker.last_heartbeat_at ? "unreported" : "none";
  if (report.state === "locked") return "unlocking";
  return DAEMON_STATES.includes(report.state) ? (report.state as UpdateState) : "other";
}

export const HUB_READ_FRESH_MS = 10 * 60 * 1000;

export const UPDATE_NOW_FEATURE = "update_now";

type Nightly = NonNullable<Worker["nightly"]>;

export function staleNightly(nightly: Nightly | null, now: number | null): Nightly | null {
  if (!nightly || now === null) return null;
  const read = Date.parse(nightly.read_at);
  return Number.isFinite(read) && now - read > HUB_READ_FRESH_MS ? nightly : null;
}

export function openUpdateNow(worker: Pick<Worker, "update_now">): Worker["update_now"] {
  const request = worker.update_now;
  return request && request.ended_at === null ? request : null;
}

export type UpdateNowOffer =
  | { kind: "hidden" }
  | { kind: "open" }
  | { kind: "ready" }
  | { kind: "blocked"; why: "locked" | "unsupported" | "tooOld" };

type Offered = Pick<Worker, "status" | "version_locked" | "self_update" | "update_now" | "nightly" | "agent_commit" | "features">;

export function nightlyCommit(worker: Pick<Worker, "nightly" | "self_update">): string | null {
  return worker.nightly?.commit ?? worker.self_update?.nightly_commit ?? null;
}

export function updateNowOffer(worker: Offered): UpdateNowOffer {
  if (worker.status === "revoked") return { kind: "hidden" };
  if (openUpdateNow(worker)) return { kind: "open" };
  const report = worker.self_update;
  const nightly = nightlyCommit(worker);
  const behind = Boolean(worker.agent_commit && nightly && worker.agent_commit !== nightly);
  // The hub refuses a worker on the commit it read, whatever an earlier attempt left in the report.
  if (worker.nightly && worker.agent_commit === worker.nightly.commit) return { kind: "hidden" };
  if (!behind && !lastUpdateFailed(report)) return { kind: "hidden" };
  if (worker.version_locked) return { kind: "blocked", why: "locked" };
  if (report && (report.state === "unsupported" || report.state === "locked")) return { kind: "blocked", why: "unsupported" };
  if (!(worker.features ?? []).includes(UPDATE_NOW_FEATURE)) return { kind: "blocked", why: "tooOld" };
  return { kind: "ready" };
}

export type UpdateNowPhase = "offline" | "installing" | "runs" | "asked" | "starting";

export function updateNowPhase(worker: Pick<Worker, "status" | "self_update" | "held_runs" | "update_now">): UpdateNowPhase {
  if (worker.status === "offline") return "offline";
  if (worker.self_update?.state === "updating") return "installing";
  if (worker.held_runs > 0) return "runs";
  const taken = worker.self_update?.update_now?.requested_at;
  const asked = worker.update_now?.requested_at;
  return taken && asked && Date.parse(taken) === Date.parse(asked) ? "starting" : "asked";
}
