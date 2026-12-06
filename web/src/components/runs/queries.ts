import { keepPreviousData, queryOptions } from "@tanstack/react-query";
import type { Route } from "next";

import { projectHref } from "@/components/shell/nav";
import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { ApiSource } from "@/lib/queries";
import type { RequestedRuntime } from "@/lib/runtimes";

import type {
  Approval, AuthorRunRequest, AuthorTimeout, DiffLink, DispatchRequest, PlanRunRequest, PlanTimeout, Run, RunControl,
  RunList, RunMessage, RunMode, RunQuery, RunState, Schemas,
} from "./run-types";

export type { RequestedRuntime };
export type {
  ActiveRun, Approval, AuthorRunRequest, AuthorTimeout, ChatMessage, ChatStatus, DiffLink, DispatchRequest,
  PlanRunRequest, PlanTimeout, ReadySteps, Run, RunChat, RunControl, RunEvent, RunEventKind, RunEventPage, RunKind,
  RunLease, RunList, RunMessage, RunMode, RunQuery, RunState, StateCounts, StepReadiness,
} from "./run-types";

export const RUN_STATES = [
  "queued",
  "leased",
  "running",
  "interactive",
  "verifying",
  "waiting",
  "review",
  "parked",
  "done",
  "failed",
  "lost",
  "cancelled",
  "idle",
  "ended",
] as const satisfies readonly RunState[];
export const HELD_STATES = ["leased", "running", "interactive", "verifying", "waiting"] as const satisfies readonly RunState[];
export const ACTIVE_STATES = ["queued", ...HELD_STATES, "review", "parked"] as const satisfies readonly RunState[];
export const RUNTIMES = ["claude-code", "opencode", "codex"] as const satisfies readonly RequestedRuntime[];
export const STEADY_SECONDS = 120;
export const STEADY_GAP_SECONDS = 30;
export const MODES = ["headless", "interactive"] as const satisfies readonly RunMode[];
export const APPROVALS = ["review", "auto"] as const satisfies readonly Approval[];

export const LIVE_REFRESH_MS = 5_000;
export const IDLE_REFRESH_MS = 30_000;
export const RUNS_PAGE = 50;
export const SUMMARY_LIMIT = 200;
export const TIMEOUT_CHOICES = [30, 60, 120, 240] as const;
export const DEFAULT_TIMEOUT = 60;
export const PLAN_TIMEOUT_CHOICES = [2, 4, 8, 24] as const satisfies readonly PlanTimeout[];
export const DEFAULT_PLAN_TIMEOUT: PlanTimeout = 24;
export const MAX_MODEL_CHARS = 200;
export const MAX_DISPATCH_STEPS = 50; // `MAX_DISPATCH_STEPS` of the API
export const MAX_QUERY = 200;

const ACTIVE = new Set<string>([...ACTIVE_STATES, "idle"]);

export function isActiveState(state: string): boolean {
  return ACTIVE.has(state);
}

export function hasActiveRuns(list: Pick<RunList, "counts"> | undefined): boolean {
  if (!list) return false;
  return [...ACTIVE_STATES, "idle" as const].some((state) => list.counts[state] > 0);
}

export function refreshInterval(query: { state: { data?: RunList } }): number {
  return hasActiveRuns(query.state.data) ? LIVE_REFRESH_MS : IDLE_REFRESH_MS;
}

function apiQuery(query: RunQuery) {
  return {
    ...(query.states && query.states.length ? { state: [...query.states] } : {}),
    ...(query.planId ? { plan_id: query.planId } : {}),
    ...(query.step ? { step: query.step } : {}),
    ...(query.workerId ? { worker_id: query.workerId } : {}),
    ...(query.kind ? { kind: query.kind } : {}),
    ...(query.account ? { account: query.account } : {}),
    ...(query.sessionRunId ? { session_run_id: query.sessionRunId } : {}), ...(query.group ? { group: query.group } : {}),
    ...(query.q ? { q: query.q } : {}),
    limit: query.limit ?? RUNS_PAGE,
    offset: query.offset ?? 0,
  };
}

function keyOf(query: RunQuery) {
  return {
    states: [...(query.states ?? [])],
    planId: query.planId ?? null,
    step: query.step ?? null,
    workerId: query.workerId ?? null,
    kind: query.kind ?? null, account: query.account ?? null, sessionRunId: query.sessionRunId ?? null, group: query.group ?? null,
    q: query.q ?? "",
    limit: query.limit ?? RUNS_PAGE,
    offset: query.offset ?? 0,
  };
}

export const runKeys = {
  all: (project: string) => ["projects", project, "runs"] as const,
  list: (project: string, query: RunQuery) => ["projects", project, "runs", "list", keyOf(query)] as const,
  summary: (project: string) => ["projects", project, "runs", "summary"] as const,
  ready: (project: string, plan: string) => ["projects", project, "plans", plan, "ready-steps"] as const,
};

export const runsQuery = (api: ApiSource, project: string, query: RunQuery) =>
  queryOptions({
    queryKey: runKeys.list(project, query),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/runs", { params: { path: { project }, query: apiQuery(query) }, signal })),
    placeholderData: keepPreviousData, // the last page stays on screen while the next filter or page loads
    refetchInterval: refreshInterval,
  });

export const runsSummaryQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: runKeys.summary(project),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/runs", { params: { path: { project }, query: apiQuery({ states: ACTIVE_STATES, limit: SUMMARY_LIMIT }) }, signal })),
    refetchInterval: refreshInterval,
  });

export const readyStepsQuery = (api: ApiSource, project: string, plan: string) =>
  queryOptions({
    queryKey: runKeys.ready(project, plan),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/projects/{project}/plans/{plan_id}/ready-steps", {
          params: { path: { project, plan_id: plan } },
          signal,
        }),
      ),
    staleTime: 0, // readiness changes as other runs move; ask each time a dialog or step page needs it
  });

export async function dispatchRuns(api: ApiClient, project: string, body: DispatchRequest): Promise<Run[]> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/runs", { params: { path: { project } }, body: body as Schemas["Dispatch"], headers }));
}

export async function dispatchPlanRun(api: ApiClient, project: string, body: PlanRunRequest): Promise<Run> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/plan-runs", { params: { path: { project } }, body: body as Schemas["PlanRunDispatch"], headers }));
}

export function planActiveRunsQuery(planId: string): RunQuery {
  return { planId, states: ACTIVE_STATES, limit: SUMMARY_LIMIT };
}

export const STEP_RUNS = 10;

export function stepRunsQuery(planId: string, stepKey: string): RunQuery {
  return { planId, step: stepKey, limit: STEP_RUNS };
}

export const RUNS_SEGMENT = "runs";

export function runsHref(project: string): Route {
  return projectHref(project, RUNS_SEGMENT);
}

// One run: its page, its log, the owner's controls and its diff.

export const TERMINAL_STATES = ["done", "failed", "lost", "cancelled"] as const satisfies readonly RunState[];
export const TAKEOVER_STATES = ["leased", "running"] as const satisfies readonly RunState[];
export const HANDBACK_STATES = ["interactive"] as const satisfies readonly RunState[];
export const MESSAGE_STATES = ["queued", ...HELD_STATES] as const satisfies readonly RunState[];
export const MAX_MESSAGE_BYTES = 8 * 1024;
export const EVENTS_PAGE = 1000;

export function isTerminalState(state: string): boolean {
  return state === "ended" || (TERMINAL_STATES as readonly string[]).includes(state);
}

export function parseRunId(text: string): number | null {
  if (!/^[1-9][0-9]{0,18}$/.test(text)) return null;
  const id = Number(text);
  return Number.isSafeInteger(id) ? id : null;
}

export function runHref(project: string, id: number): Route {
  return projectHref(project, `${RUNS_SEGMENT}/${id}`);
}

export const RUN_VIEW_PARAM = "view";

export function runTerminalHref(project: string, id: number): Route {
  return `${runHref(project, id)}?${RUN_VIEW_PARAM}=terminal` as Route;
}

export function runDiffHref(project: string, id: number): Route {
  return projectHref(project, `${RUNS_SEGMENT}/${id}/diff`);
}

export function runStreamPath(project: string, id: number, after: number): string {
  return `/v1/projects/${encodeURIComponent(project)}/runs/${id}/stream?after=${after}`;
}

export function runKey(project: string, id: number) {
  return ["projects", project, "runs", "one", id] as const;
}

export const runQuery = (api: ApiSource, project: string, id: number) =>
  queryOptions({
    queryKey: runKey(project, id),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/runs/{run_id}", { params: { path: { project, run_id: id } }, signal })),
    refetchInterval: (query) => (query.state.data && isActiveState(query.state.data.state) ? LIVE_REFRESH_MS : false),
  });

export function runCredentialsKey(project: string, id: number) {
  return [...runKey(project, id), "credentials"] as const;
}

export const runCredentialsQuery = (api: ApiSource, project: string, id: number, active: boolean) =>
  queryOptions({
    queryKey: runCredentialsKey(project, id),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/runs/{run_id}/credentials", { params: { path: { project, run_id: id } }, signal })),
    refetchInterval: active ? LIVE_REFRESH_MS : false,
  });

export function runEvents(api: ApiClient, project: string, id: number, after: number, signal?: AbortSignal) {
  return call(
    api.GET("/v1/projects/{project}/runs/{run_id}/events", {
      params: { path: { project, run_id: id }, query: { after, limit: EVENTS_PAGE } },
      signal,
    }),
  );
}

export const RECENT_EVENTS = 200;

export const recentEventsQuery = (api: ApiSource, project: string, id: number, lastSeq: number) =>
  queryOptions({
    queryKey: [...runKey(project, id), "recent", lastSeq] as const,
    queryFn: ({ signal }) => runEvents(api(), project, id, Math.max(0, lastSeq - RECENT_EVENTS), signal),
    staleTime: Infinity, // the events before a seq never change
    placeholderData: keepPreviousData,
  });

export async function controlRun(api: ApiClient, project: string, id: number, action: RunControl): Promise<Run> {
  const headers = await csrfHeaders(api);
  const params = { path: { project, run_id: id } };
  switch (action) {
    case "cancel":
      return call(api.POST("/v1/projects/{project}/runs/{run_id}/cancel", { params, headers }));
    case "takeover":
      return call(api.POST("/v1/projects/{project}/runs/{run_id}/takeover", { params, headers }));
    case "handback":
      return call(api.POST("/v1/projects/{project}/runs/{run_id}/handback", { params, headers }));
    case "approve":
      return call(api.POST("/v1/projects/{project}/runs/{run_id}/approve", { params, headers }));
    case "rerun":
      return call(api.POST("/v1/projects/{project}/runs/{run_id}/rerun", { params, headers }));
  }
}

export async function sendRunMessage(api: ApiClient, project: string, id: number, text: string, files: number[] = []): Promise<RunMessage> {
  const headers = await csrfHeaders(api);
  const body = files.length ? { text, attachment_ids: files } : { text };
  return call(api.POST("/v1/projects/{project}/runs/{run_id}/messages", { params: { path: { project, run_id: id } }, body, headers }));
}

export function runDiffLink(api: ApiClient, project: string, id: number, download = false): Promise<DiffLink> {
  return call(
    api.GET("/v1/projects/{project}/runs/{run_id}/diff", {
      params: { path: { project, run_id: id }, query: { download } },
    }),
  );
}

export * from "./decision-queries";

export const AUTHOR_RUNTIME = "claude-code" as const satisfies RequestedRuntime;
export const AUTHOR_TIMEOUT_CHOICES = [1, 2, 4] as const satisfies readonly AuthorTimeout[];
export const DEFAULT_AUTHOR_TIMEOUT: AuthorTimeout = 2;
export const MAX_REQUEST_BYTES = 16 * 1024;
export const CHAT_REFRESH_MS = 3_000;

export async function dispatchAuthorRun(api: ApiClient, project: string, body: AuthorRunRequest): Promise<Run> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/author-runs", { params: { path: { project } }, body, headers }));
}

export function chatKey(project: string, id: number) {
  return [...runKey(project, id), "chat"] as const;
}

export const chatQuery = (api: ApiSource, project: string, id: number) =>
  queryOptions({
    queryKey: chatKey(project, id),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/runs/{run_id}/chat", { params: { path: { project, run_id: id } }, signal })),
    refetchInterval: (query) => (query.state.data?.status === "ended" ? false : CHAT_REFRESH_MS),
  });

export async function finishChat(api: ApiClient, project: string, id: number): Promise<Run> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/runs/{run_id}/finish", { params: { path: { project, run_id: id } }, headers }));
}

export const CHAT_TAB = "chat";

export function runChatHref(project: string, id: number): Route {
  return `${runHref(project, id)}?tab=${CHAT_TAB}` as Route;
}
