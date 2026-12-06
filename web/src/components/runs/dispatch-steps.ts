import type { ActiveRun, StepReadiness } from "./queries";

export function splitSteps(steps: readonly StepReadiness[]): { open: StepReadiness[]; settled: StepReadiness[] } {
  const open: StepReadiness[] = [];
  const settled: StepReadiness[] = [];
  for (const step of steps) (step.status === "pending" ? open : settled).push(step);
  return { open, settled };
}

export function readySelection(selected: readonly string[], steps: readonly StepReadiness[]): string[] {
  const ready = new Set(steps.filter((step) => step.ready).map((step) => step.key));
  return selected.filter((key) => ready.has(key));
}

export function selectedRepos(selected: readonly string[], steps: readonly StepReadiness[]): string[] {
  const keys = new Set(selected);
  return [...new Set(steps.filter((step) => keys.has(step.key) && step.repo).map((step) => step.repo as string))];
}

export type PlanRunHold = { planId: string; run: ActiveRun };

export function planRunReason({ planId, run }: PlanRunHold): string {
  return `plan ${planId} has plan run #${run.id}, ${run.state}, dispatched by ${run.dispatched_by}`;
}
