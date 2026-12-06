import { canRerun, type Overview, type OverviewRun } from "@/components/home/model";
import type { PlanSummary } from "@/lib/plans";

export type Grant = { project: string; role: string };

export type Scope = string | null;

export const IDLE_LIMIT = 5;
export const QUERY_LIMIT = 8;
export const IDLE_PLAN_RUNS = 3;
export const RUN_SEARCH_LIMIT = QUERY_LIMIT;
export const SEARCH_DEBOUNCE_MS = 150;
export const MAX_SCOPE_PROJECTS = 20;

export function fold(text: string): string {
  return text.toLocaleLowerCase().normalize("NFD").replace(/\p{M}/gu, "").replace(/đ/g, "d");
}

export function queryWords(query: string): string[] {
  return fold(query).split(/\s+/).filter(Boolean);
}

export function matchesWords(words: readonly string[], haystack: string): boolean {
  if (words.length === 0) return true;
  const text = fold(haystack);
  return words.every((word) => text.includes(word));
}

export function runSearchText(query: string): string {
  return query.trim().slice(0, 200);
}

export function canWrite(role: string | null | undefined): boolean {
  return role === "writer" || role === "admin";
}

export function roleIn(grants: readonly Grant[], project: string): string | null {
  return grants.find((grant) => grant.project === project)?.role ?? null;
}

export function grantedProjects(grants: readonly Grant[]): string[] {
  return [...new Set(grants.map((grant) => grant.project))].sort((a, b) => a.localeCompare(b));
}

export function initialScope(current: string | null, projects: readonly string[]): Scope {
  return current !== null && projects.includes(current) ? current : null;
}

export function scopeCycle(projects: readonly string[]): Scope[] {
  return [...projects, null];
}

export function stepScope(cycle: readonly Scope[], scope: Scope, step: 1 | -1): Scope {
  if (cycle.length === 0) return null;
  const index = cycle.indexOf(scope);
  const from = index < 0 ? (step === 1 ? -1 : 0) : index;
  return cycle[(from + step + cycle.length) % cycle.length];
}

export function scopeProjects(scope: Scope, projects: readonly string[]): string[] {
  return scope === null ? projects.slice(0, MAX_SCOPE_PROJECTS) : [scope];
}

export type PlanRunOffer = { project: string; planId: string; title: string; left: number };

export function planRunOffers(plans: readonly { project: string; plans: readonly PlanSummary[] }[], grants: readonly Grant[]): PlanRunOffer[] {
  return plans.flatMap(({ project, plans: list }) =>
    canWrite(roleIn(grants, project))
      ? list
          .filter((plan) => plan.area === "active" && plan.steps_done < plan.steps_total)
          .map((plan) => ({ project, planId: plan.plan_id, title: plan.title ?? plan.plan_id, left: plan.steps_total - plan.steps_done }))
      : [],
  );
}

export type ReviseOffer = { project: string; planId: string; title: string };

export function reviseOffers(plans: readonly { project: string; plans: readonly PlanSummary[] }[], grants: readonly Grant[]): ReviseOffer[] {
  return plans.flatMap(({ project, plans: list }) =>
    canWrite(roleIn(grants, project))
      ? list.filter((plan) => plan.area === "active").map((plan) => ({ project, planId: plan.plan_id, title: plan.title ?? plan.plan_id }))
      : [],
  );
}

export function dispatchProjects(projects: readonly string[], grants: readonly Grant[]): string[] {
  return projects.filter((project) => canWrite(roleIn(grants, project)));
}

export function canRegister(grants: readonly Grant[]): boolean {
  return grants.some((grant) => canWrite(grant.role));
}

function sameStep(a: OverviewRun, b: OverviewRun): boolean {
  return a.project === b.project && a.plan_id === b.plan_id && a.step_key === b.step_key;
}

export function rerunCandidate(overview: Pick<Overview, "recent_runs" | "active_runs" | "projects">, viewer: string | null, scope: Scope): OverviewRun | null {
  const later = [...overview.active_runs, ...overview.recent_runs];
  return (
    overview.recent_runs.find(
      (run) =>
        (scope === null || run.project === scope) &&
        canRerun(run, viewer, overview.projects) &&
        !later.some((other) => other.id > run.id && sameStep(other, run)),
    ) ?? null
  );
}

export function overviewRuns(overview: Pick<Overview, "active_runs" | "recent_runs"> | undefined, scope: Scope): OverviewRun[] {
  if (!overview) return [];
  const seen = new Set<string>();
  return [...overview.active_runs, ...overview.recent_runs].filter((run) => {
    const key = `${run.project}#${run.id}`;
    if (seen.has(key) || (scope !== null && run.project !== scope)) return false;
    seen.add(key);
    return true;
  });
}

export function runHaystack(run: {
  id: number;
  title: string | null;
  plan_id: string;
  step_key: string | null;
  project: string;
  dispatched_by: string;
  plan_title?: string | null;
  worker?: string | null;
}): string {
  return [`#${run.id}`, run.title, run.plan_title, run.plan_id, run.step_key, run.project, run.worker, run.dispatched_by]
    .filter(Boolean)
    .join(" ");
}

export function runTitle(run: {
  kind: string;
  title: string | null;
  step_key: string | null;
  plan_id: string;
  plan_title?: string | null;
}): string {
  if (run.kind === "plan" || run.step_key === null) return run.plan_title ?? run.title ?? run.plan_id;
  return run.title ?? run.step_key ?? run.plan_id;
}

export function orderPlans<T extends Pick<PlanSummary, "area" | "updated_at">>(plans: readonly T[]): T[] {
  return [...plans].sort((a, b) => (a.area === b.area ? b.updated_at.localeCompare(a.updated_at) : a.area === "active" ? -1 : 1));
}
