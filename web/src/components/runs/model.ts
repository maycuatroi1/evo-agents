import type { Worker } from "@/components/workers/queries";
import type { PlanStep, PlanView } from "@/lib/plans";

import {
  isActiveState,
  MAX_MODEL_CHARS,
  MAX_REQUEST_BYTES,
  type RequestedRuntime,
  type Run,
  type RunState,
  RUNTIMES,
  type StepReadiness,
} from "./queries";

// A run's timing.

export type RunTiming = {
  startedAt: string | null;
  durationMs: number | null;
  waiting: boolean;
};

export function runTiming(run: Pick<Run, "state" | "queued_at" | "leased_at" | "started_at" | "finished_at">, now: number | null): RunTiming {
  if (run.state === "queued") {
    return { startedAt: null, durationMs: now === null ? null : Math.max(0, now - Date.parse(run.queued_at)), waiting: true };
  }
  const startedAt = run.started_at ?? run.leased_at;
  const end = run.finished_at ? Date.parse(run.finished_at) : isActiveState(run.state) ? now : null;
  const durationMs = startedAt && end !== null ? Math.max(0, end - Date.parse(startedAt)) : null;
  return { startedAt, durationMs, waiting: false };
}

export function durationParts(ms: number): { hours: number; minutes: number } {
  const minutes = Math.floor(ms / 60_000);
  return { hours: Math.floor(minutes / 60), minutes: minutes % 60 };
}

export type RuntimeName = (typeof RUNTIMES)[number];

export function runtimeAvailable(report: unknown): boolean {
  if (typeof report === "object" && report !== null && !Array.isArray(report)) {
    const value = (report as Record<string, unknown>).available;
    return value === undefined || value === true;
  }
  return report === true || (typeof report === "string" && report.length > 0);
}

export function workerRuntimes(worker: Pick<Worker, "runtimes">): RuntimeName[] {
  return RUNTIMES.filter((runtime) => runtimeAvailable(worker.runtimes[runtime]));
}

export function dispatchWorkers(workers: readonly Worker[], login: string, project: string): Worker[] {
  return workers
    .filter((worker) => (worker.owner === login || worker.shared) && worker.status !== "revoked" && worker.projects.includes(project))
    .sort((a, b) => Number(a.owner !== login) - Number(b.owner !== login) || a.name.localeCompare(b.name));
}

export type FitProblem =
  | { kind: "draining" }
  | { kind: "runtime"; runtime: RequestedRuntime }
  | { kind: "checkout"; repos: string[] }
  | { kind: "sessionPerStep" };

export type WorkerFit = {
  worker: Worker;
  fit: "now" | "busy" | "offline" | "no";
  problem: FitProblem | null;
  free: number;
};

export type FitRequest = { project: string; runtime: RequestedRuntime; repos: readonly string[]; sessionPerStep?: boolean };

export const SESSION_PER_STEP = "session_per_step";

export function runsSessionPerStep(worker: Pick<Worker, "features">): boolean {
  return (worker.features ?? []).includes(SESSION_PER_STEP);
}

export const CLONES_CHECKOUTS = "clones_checkouts";

export function clonesCheckouts(worker: Pick<Worker, "features">): boolean {
  return (worker.features ?? []).includes(CLONES_CHECKOUTS);
}

export function fitWorker(worker: Worker, request: FitRequest): WorkerFit {
  const free = Math.max(worker.slots - worker.held_runs, 0);
  const no = (problem: FitProblem): WorkerFit => ({ worker, fit: "no", problem, free });
  if (worker.status === "draining" || worker.drained_at !== null) return no({ kind: "draining" });
  const runtimes = workerRuntimes(worker);
  if (request.runtime === "any" ? runtimes.length === 0 : !runtimes.includes(request.runtime as RuntimeName)) {
    return no({ kind: "runtime", runtime: request.runtime });
  }
  const missing = request.repos.filter((repo) => !(`${request.project}/${repo}` in worker.checkouts));
  if (missing.length > 0 && !clonesCheckouts(worker)) return no({ kind: "checkout", repos: missing });
  if (request.sessionPerStep && !runsSessionPerStep(worker)) return no({ kind: "sessionPerStep" });
  if (worker.status !== "online") return { worker, fit: "offline", problem: null, free };
  return { worker, fit: free > 0 ? "now" : "busy", problem: null, free };
}

export function runtimeCount(workers: readonly Worker[], runtime: RequestedRuntime): number {
  return workers.filter((worker) => {
    const runtimes = workerRuntimes(worker);
    return runtime === "any" ? runtimes.length > 0 : runtimes.includes(runtime as RuntimeName);
  }).length;
}

export type DispatchOutlook =
  | { kind: "nothing" }
  | { kind: "noWorker" }
  | { kind: "pinned"; fit: WorkerFit }
  | { kind: "now"; fits: WorkerFit[] }
  | { kind: "later"; fits: WorkerFit[] }
  | { kind: "none"; fits: WorkerFit[] };

export function dispatchOutlook(
  runs: number,
  workers: readonly Worker[],
  request: FitRequest,
  pinned: number | null,
): DispatchOutlook {
  if (runs === 0) return { kind: "nothing" };
  if (pinned !== null) {
    const worker = workers.find((candidate) => candidate.id === pinned);
    return worker ? { kind: "pinned", fit: fitWorker(worker, request) } : { kind: "noWorker" };
  }
  if (workers.length === 0) return { kind: "noWorker" };
  const fits = workers.map((worker) => fitWorker(worker, request));
  const now = fits.filter((fit) => fit.fit === "now");
  if (now.length) return { kind: "now", fits: now };
  const later = fits.filter((fit) => fit.fit === "busy" || fit.fit === "offline");
  if (later.length) return { kind: "later", fits: later };
  return { kind: "none", fits };
}

export function pinRefused(outlook: DispatchOutlook): boolean {
  return outlook.kind === "pinned" && outlook.fit.fit === "no" && outlook.fit.problem?.kind !== "draining";
}

export function outlookFine(outlook: DispatchOutlook): boolean {
  return outlook.kind === "now" || outlook.kind === "nothing" || (outlook.kind === "pinned" && outlook.fit.fit === "now");
}

export function chosenWorker(workers: readonly Worker[], request: FitRequest, picked: number | "any" | null, runs = 1): number | null {
  if (picked === "any") return null;
  if (picked !== null && workers.some((worker) => worker.id === picked)) return picked;
  const found = workers.map((worker) => fitWorker(worker, request)).find((fit) => fit.fit === "now" && fit.free >= runs);
  return found ? found.worker.id : null;
}

export function runtimeModels(report: unknown): string[] {
  if (typeof report !== "object" || report === null || Array.isArray(report)) return [];
  const models = (report as Record<string, unknown>).models;
  return Array.isArray(models) ? models.filter((model): model is string => typeof model === "string" && model.trim() !== "") : [];
}

export function modelSuggestions(workers: readonly Pick<Worker, "runtimes">[], runtime: RequestedRuntime): string[] {
  if (runtime === "any") return [];
  const found = new Set<string>();
  for (const worker of workers) {
    const report = worker.runtimes[runtime];
    if (runtimeAvailable(report)) for (const model of runtimeModels(report)) found.add(model);
  }
  return [...found].sort((a, b) => a.localeCompare(b));
}

export type ModelProblem = "line" | "long" | "runtime";

export function readModel(text: string, runtime: RequestedRuntime, gateway: readonly string[] = []): { model: string | null; problem: ModelProblem | null } {
  const model = text.trim();
  if (!model) return { model: null, problem: null };
  // The API's LINE pattern: one line, without control characters.
  if (/[\u0000-\u001f\u007f]/.test(model)) return { model, problem: "line" };
  if ([...model].length > MAX_MODEL_CHARS) return { model, problem: "long" };
  // A provider's model (`gateway`) runs through the hub's model gateway, which picks the runtime for any.
  if (runtime === "any" && !gateway.includes(model)) return { model, problem: "runtime" };
  return { model, problem: null };
}

export function isCheckpoint(step: Pick<PlanStep, "title" | "what" | "extra">): boolean {
  if (step.extra.some(([key, value]) => key === "checkpoint" && value === true)) return true;
  return /\bcheck-?point\b/i.test(step.title ?? "") || /^\s*check-?point\b/i.test(step.what ?? "");
}

export const DEFAULT_BRANCHES = ["main", "master"] as const;

export type PlanRunRepo = {
  repo: string;
  branch: string | null;
  defaultBranch: boolean;
};

export type PlanRunScope = {
  steps: StepReadiness[];
  pending: number;
  inProgress: number;
  blocked: number;
  repos: PlanRunRepo[];
  unplaced: string[];
  checkpoints: PlanStep[];
};

export function planRunScope(
  steps: readonly StepReadiness[],
  plan: Pick<PlanView, "steps" | "repos">,
  defaults: Readonly<Record<string, string | null | undefined>> = {},
): PlanRunScope {
  const open = steps.filter((step) => step.status !== "done");
  const repos = new Map<string, PlanRunRepo>();
  const unplaced: string[] = [];
  for (const step of open) {
    if (!step.repo) {
      unplaced.push(step.key);
      continue;
    }
    if (repos.has(step.repo)) continue;
    const branch = plan.repos.find((entry) => entry.repo === step.repo)?.branch ?? null;
    const known = defaults[step.repo];
    const defaultBranch = branch !== null && ((DEFAULT_BRANCHES as readonly string[]).includes(branch) || branch === known);
    repos.set(step.repo, { repo: step.repo, branch, defaultBranch });
  }
  const keys = new Set(open.map((step) => step.key));
  return {
    steps: open,
    pending: open.filter((step) => step.status === "pending" || step.status === null).length,
    inProgress: open.filter((step) => step.status === "in_progress").length,
    blocked: open.filter((step) => step.status === "blocked").length,
    repos: [...repos.values()],
    unplaced,
    checkpoints: plan.steps.filter((step) => keys.has(step.key) && isCheckpoint(step)),
  };
}

export function activePlanRun<R extends Pick<Run, "kind" | "plan_id" | "state">>(runs: readonly R[], planId: string): R | null {
  return runs.find((run) => run.kind === "plan" && run.plan_id === planId && isActiveState(run.state)) ?? null;
}

export const CURATOR_PLAN_PREFIX = "curator-";

export function isCuratorPlan(planId: string): boolean {
  return planId.startsWith(CURATOR_PLAN_PREFIX);
}

export type PlanRunLock =
  | { kind: "planRun"; id: number; state: RunState }
  | { kind: "stepRun"; id: number; state: RunState; step: string }
  | { kind: "trace"; id: number; system: string; state: RunState }
  | { kind: "noPending" };

export function planRunLock(
  runs: readonly Pick<Run, "id" | "kind" | "plan_id" | "state" | "step_key">[],
  planId: string,
  pending: number,
  trace: { id: number; system: string; state: RunState } | null = null,
): PlanRunLock | null {
  if (trace) return { kind: "trace", id: trace.id, system: trace.system, state: trace.state };
  const active = runs.filter((run) => run.plan_id === planId && isActiveState(run.state));
  const plan = active.find((run) => run.kind === "plan");
  if (plan) return { kind: "planRun", id: plan.id, state: plan.state };
  const step = [...active].sort((a, b) => a.id - b.id)[0];
  if (step) return { kind: "stepRun", id: step.id, state: step.state, step: step.step_key ?? "" };
  return pending > 0 ? null : { kind: "noPending" };
}

export type PlanRunPhase = "queued" | "running" | "waiting" | "parked" | "review";

export function planRunPhase(state: RunState): PlanRunPhase {
  if (state === "queued" || state === "waiting" || state === "parked" || state === "review") return state;
  return "running";
}

export function harnessRepo(harness: { path: string } | null | undefined): string | null {
  if (!harness || typeof harness.path !== "string") return null;
  const name = harness.path.replaceAll("\\", "/").replace(/\/+$/, "").split("/").pop() ?? "";
  return name === "" || name === "." || name === ".." || name === "~" ? null : name;
}

export function workerFitsNow(worker: Worker, request: FitRequest): boolean {
  return fitWorker(worker, request).fit === "now";
}

export function authorWorker(workers: readonly Worker[], request: FitRequest, picked: number | null): number | null {
  if (picked !== null && workers.some((worker) => worker.id === picked)) return picked;
  const fits = workers.map((worker) => fitWorker(worker, request));
  const best = fits.find((fit) => fit.fit === "now") ?? fits.find((fit) => fit.fit !== "no") ?? fits[0];
  return best ? best.worker.id : null;
}

export type RequestProblem = "blank" | "long";

export function readRequest(text: string): { request: string; problem: RequestProblem | null } {
  if (!text.trim()) return { request: text, problem: "blank" };
  if (new TextEncoder().encode(text).length > MAX_REQUEST_BYTES) return { request: text, problem: "long" };
  return { request: text, problem: null };
}

export function taskBranch(run: Pick<Run, "id" | "branch">): string {
  return run.branch ?? `task/${run.id}`;
}
