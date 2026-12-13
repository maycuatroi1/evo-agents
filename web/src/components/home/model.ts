import type { Route } from "next";

import type { components } from "@/lib/api/schema";
import { isWait, onlyWaits } from "@/lib/waits";

type Schemas = components["schemas"];
export type Overview = Schemas["Overview"];
export type OverviewRun = Schemas["OverviewRun"];
export type OverviewDecision = Schemas["OverviewDecision"];
export type OverviewProject = Schemas["OverviewProject"];
export type OverviewAuthorWait = Schemas["OverviewAuthorWait"];

export const HOME_LIVE_MS = 5_000;
export const HOME_IDLE_MS = 30_000;

export const RUNNING_STATES = ["leased", "running", "interactive", "verifying"] as const satisfies readonly OverviewRun["state"][];

export function isRunningState(state: string): boolean {
  return (RUNNING_STATES as readonly string[]).includes(state);
}

export function hasWork(overview: Pick<Overview, "active_runs" | "open_decisions" | "counts"> & Partial<Pick<Overview, "author_waiting">> | undefined): boolean {
  if (!overview) return false;
  const { counts } = overview;
  return (
    overview.active_runs.length > 0 ||
    overview.open_decisions.length > 0 ||
    (overview.author_waiting?.length ?? 0) > 0 ||
    counts.running > 0 ||
    counts.queued > 0 ||
    counts.waiting_on_you > 0
  );
}

export function homeRefreshInterval(query: { state: { data?: Overview } }): number {
  return hasWork(query.state.data) ? HOME_LIVE_MS : HOME_IDLE_MS;
}

export function decisionsForYou(overview: Pick<Overview, "open_decisions">): OverviewDecision[] {
  return overview.open_decisions.filter((decision) => decision.yours && !isWait(decision));
}

export function runningRuns(overview: Pick<Overview, "active_runs">): OverviewRun[] {
  return overview.active_runs.filter((run) => isRunningState(run.state));
}

export function oldestQueued(overview: Pick<Overview, "active_runs">): OverviewRun | null {
  return overview.active_runs.filter((run) => run.state === "queued").at(-1) ?? null;
}

export function lastFailed(
  overview: Pick<Overview, "recent_runs" | "done_by_day"> & { counts: Pick<Overview["counts"], "failed_7d"> },
): OverviewRun | null {
  if (overview.counts.failed_7d === 0) return null;
  const since = overview.done_by_day[0] ? Date.parse(overview.done_by_day[0].day) : Number.NEGATIVE_INFINITY;
  const inWindow = (run: OverviewRun) => run.finished_at === null || Date.parse(run.finished_at) >= since;
  return overview.recent_runs.find((run) => run.state === "failed" && inWindow(run)) ?? null;
}

export function runPlace(run: Pick<OverviewRun, "kind" | "machine" | "worker">): string | null {
  return run.kind === "local" ? (run.machine ?? null) : (run.worker ?? null);
}

export function decisionOfRun(overview: Pick<Overview, "open_decisions">, run: Pick<OverviewRun, "id" | "project">): OverviewDecision | null {
  return overview.open_decisions.find((decision) => decision.run_id === run.id && decision.project === run.project) ?? null;
}

export function waitOfRun(overview: Pick<Overview, "open_decisions">, run: Pick<OverviewRun, "id" | "project">): OverviewDecision | null {
  const open = overview.open_decisions.filter((decision) => decision.run_id === run.id && decision.project === run.project);
  return onlyWaits(open) ? (open.find(isWait) ?? null) : null;
}

export const RERUN_STATES = ["failed", "lost"] as const satisfies readonly OverviewRun["state"][];

export function canRerun(
  run: Pick<OverviewRun, "state" | "kind" | "dispatched_by" | "project">,
  viewer: string | null,
  projects: readonly Pick<OverviewProject, "name" | "role">[],
): boolean {
  if (viewer === null || run.dispatched_by !== viewer || run.kind === "plan") return false;
  if (!(RERUN_STATES as readonly string[]).includes(run.state)) return false;
  const role = projects.find((project) => project.name === run.project)?.role;
  return role === "writer" || role === "admin";
}

export function decisionHref(id: number): Route {
  return `/inbox?decision=${id}` as Route;
}

export function utcDay(day: string): Date {
  return new Date(`${day}T00:00:00Z`);
}

export function ranFor(run: Pick<OverviewRun, "started_at" | "finished_at">, now: number | null): number | null {
  if (!run.started_at) return null;
  const end = run.finished_at ? Date.parse(run.finished_at) : now;
  return end === null ? null : Math.max(0, end - Date.parse(run.started_at));
}
