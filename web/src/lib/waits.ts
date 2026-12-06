import type { components } from "@/lib/api/schema";

type Schemas = components["schemas"];
export type WaitingOn = Schemas["WaitingOn"];
export type WaitKind = WaitingOn["kind"];
export type WorkflowRunWait = Schemas["WorkflowRunWait"];
export type WorkflowJob = Schemas["WorkflowJob"];
export type WorkflowStep = Schemas["WorkflowStep"];
export type PlanStepWait = Schemas["PlanStepWait"];
export type AgentAnswerWait = Schemas["AgentAnswerWait"];
export type MergeCheckWait = Schemas["MergeCheckWait"];
export type EventWait = Schemas["EventWait"];

export const WAIT_CATEGORY = "wait";

export function isWait(decision: { category: string }): boolean {
  return decision.category === WAIT_CATEGORY;
}

export function onlyWaits(decisions: readonly { category: string; state?: string }[]): boolean {
  const open = decisions.filter((decision) => decision.state === undefined || decision.state === "open");
  return open.length > 0 && open.every(isWait);
}

export type ActionsState = "done" | "running" | "failed" | "skipped" | "cancelled" | "queued";

const FAILED = new Set(["failure", "timed_out", "startup_failure", "action_required"]);

export function actionsState(status: string | null, conclusion: string | null): ActionsState {
  if (status === "completed" || conclusion !== null) {
    if (conclusion === null || conclusion === "success" || conclusion === "neutral") return "done";
    if (FAILED.has(conclusion)) return "failed";
    if (conclusion === "skipped") return "skipped";
    if (conclusion === "cancelled" || conclusion === "stale") return "cancelled";
    return "done";
  }
  return status === "in_progress" ? "running" : "queued";
}

export function isOver(state: ActionsState): boolean {
  return state !== "running" && state !== "queued";
}

export type WorkflowProgress = {
  state: ActionsState;
  done: number;
  total: number;
  current: { job: WorkflowJob; step: WorkflowStep; index: number } | null;
  failed: { job: WorkflowJob; step: WorkflowStep } | null;
  elapsedMs: number | null;
  leftMs: number | null;
};

function ms(value: string | null): number | null {
  if (value === null) return null;
  const time = Date.parse(value);
  return Number.isNaN(time) ? null : time;
}

export function stepsTotal(job: WorkflowJob): number {
  return Math.max(job.steps_total, job.steps.length);
}

export function workflowProgress(run: WorkflowRunWait, now: number | null): WorkflowProgress {
  const state = actionsState(run.status, run.conclusion);
  let done = 0;
  let total = 0;
  let current: WorkflowProgress["current"] = null;
  let failed: WorkflowProgress["failed"] = null;
  for (const job of run.jobs) {
    total += stepsTotal(job);
    job.steps.forEach((step, index) => {
      const stepState = actionsState(step.status, step.conclusion);
      if (isOver(stepState)) done += 1;
      if (stepState === "running" && current === null) current = { job, step, index };
      if (stepState === "failed" && failed === null) failed = { job, step };
    });
  }
  const start = ms(run.started_at) ?? ms(run.created_at);
  const end = isOver(state) ? (ms(run.updated_at) ?? ms(run.read_at)) : (now ?? ms(run.read_at));
  const elapsedMs = start !== null && end !== null ? Math.max(0, end - start) : null;
  const leftMs =
    !isOver(state) && run.typical_seconds !== null && elapsedMs !== null ? Math.max(0, run.typical_seconds * 1000 - elapsedMs) : null;
  return { state, done: Math.min(done, total), total, current, failed, elapsedMs, leftMs };
}

export function jobOpens(job: WorkflowJob): boolean {
  const state = actionsState(job.status, job.conclusion);
  return state === "running" || state === "failed";
}

export function shortSha(sha: string | null): string | null {
  return sha ? sha.slice(0, 7) : null;
}

export type WaitSubject =
  | { kind: "workflow_run"; workflow: string; done: number; total: number }
  | { kind: "plan_step"; plan: string; step: string }
  | { kind: "agent_answer"; handle: string | null; run: number | null }
  | { kind: "merge_check"; number: number }
  | { kind: "time"; at: string | null }
  | { kind: "event"; name: string }
  | { kind: "reason"; reason: string }
  | { kind: "unknown" };

export function waitSubject(on: WaitingOn | null | undefined, wakeAt: string | null = null): WaitSubject {
  if (!on) return wakeAt ? { kind: "time", at: wakeAt } : { kind: "unknown" };
  if (on.kind === "workflow_run" && on.workflow_run) {
    const run = on.workflow_run;
    const { done, total } = workflowProgress(run, null);
    return { kind: "workflow_run", workflow: run.workflow ?? run.title ?? `#${run.run_id}`, done, total };
  }
  if (on.kind === "plan_step" && on.plan_step) return { kind: "plan_step", plan: on.plan_step.plan, step: on.plan_step.step };
  if (on.kind === "agent_answer" && on.agent_answer) {
    return { kind: "agent_answer", handle: on.agent_answer.handle, run: on.agent_answer.run?.id ?? null };
  }
  if (on.kind === "merge_check" && on.merge_check) return { kind: "merge_check", number: on.merge_check.number };
  if (on.kind === "event" && on.event) return { kind: "event", name: on.event.name ?? on.event.kind };
  if (on.kind === "time") return { kind: "time", at: on.time?.wake_at ?? wakeAt };
  return { kind: "unknown" };
}

export function spanParts(spanMs: number): { hours: number; minutes: number; seconds: number } {
  const total = Math.max(0, Math.floor(spanMs / 1000));
  return { hours: Math.floor(total / 3600), minutes: Math.floor((total % 3600) / 60), seconds: total % 60 };
}

export function judgesSpoke(check: MergeCheckWait): { spoke: number; total: number } {
  return { spoke: check.judges.filter((judge) => judge.state === "passed" || judge.state === "failed").length, total: check.judges.length };
}
