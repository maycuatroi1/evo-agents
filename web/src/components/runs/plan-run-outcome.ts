import type { Route } from "next";

import type { Schemas } from "./run-types";

export type SystemDispatched = Schemas["SystemDispatched"];

export type PlanInSystem = SystemDispatched & { project: string };
export type PlanRunOutcome = Schemas["Run"] | PlanInSystem;

export function isSystemDispatched(outcome: PlanRunOutcome): outcome is PlanInSystem {
  return "trace_id" in outcome;
}

export function planTraceHref(project: string, slug: string, id: number): Route {
  return `/p/${encodeURIComponent(project)}/systems/${encodeURIComponent(slug)}?mode=observe&work=${id}` as Route;
}
