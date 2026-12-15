import { queryOptions } from "@tanstack/react-query";
import type { Route } from "next";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import { writePolicy } from "@/lib/merge-queue";
import type { ApiSource } from "@/lib/queries";

type Schemas = components["schemas"];
export type ProjectLoop = Schemas["ProjectLoop"];
export type LoopItem = Schemas["LoopItem"];
export type LoopItems = Schemas["LoopItems"];
export type LoopItemChain = Schemas["LoopItemChain"];
export type LoopChainStages = Schemas["LoopChainStages"];
export type LoopItemEvent = Schemas["LoopItemEvent"];
export type LoopGoal = Schemas["LoopGoal"];
export type ProjectGoal = Schemas["ProjectGoal"];
export type GoalWork = Schemas["GoalWork"];
export type WorkRef = Schemas["WorkRef"];
export type GoalMetric = Schemas["GoalMetric"];
export type DecisionBoard = Schemas["DecisionBoard"];
export type BoardItem = Schemas["BoardItem"];
export type BoardProposal = Schemas["BoardProposal"];
export type BoardGoal = Schemas["BoardGoal"];
export type SrsBaseline = Schemas["SrsBaseline"];
export type BaselineItem = Schemas["BaselineItem"];

export type ItemState = LoopItem["state"];
export type ItemKind = LoopItem["kind"];
export type ItemReason = NonNullable<LoopItem["reason"]>;
export type GoalStatus = ProjectGoal["status"];
export type BoardGroup = BoardItem["group"];
export type BoardKind = BoardItem["kind"];

export const ITEM_STATES = ["queued", "running", "watching", "waiting_human", "done", "cancelled"] as const satisfies readonly ItemState[];
export const ITEM_KINDS = ["brainstorm", "discover", "use_case", "build", "deliver", "act"] as const satisfies readonly ItemKind[];
export const BOARD_GROUPS = ["goal", "canvas", "policy", "exception", "srs"] as const satisfies readonly BoardGroup[];
export const LOOP_ITEMS_LIMIT = 200;
export const LOOP_REFRESH_MS = 15_000;

export function loopHref(project: string, rest = ""): Route {
  return `/p/${encodeURIComponent(project)}/loop${rest}` as Route;
}

export function itemHref(project: string, id: number): Route {
  return loopHref(project, `/items/${id}`);
}

export function goalsHref(project: string, code?: string): Route {
  const base = `/p/${encodeURIComponent(project)}/goals`;
  return (code ? `${base}/${encodeURIComponent(code)}` : base) as Route;
}

export function plansOfGoalHref(project: string, code: string): Route {
  return `/p/${encodeURIComponent(project)}/plans?goal=${encodeURIComponent(code)}` as Route;
}

export function goalWorkHref(project: string, code: string): Route {
  return `${goalsHref(project, code)}#goal-work` as Route;
}

export function decideHref(project: string): Route {
  return `/inbox?project=${encodeURIComponent(project)}` as Route;
}

export type ItemsFilter = {
  state: ItemState | null;
  kind: ItemKind | null;
  goal: string | null;
  open: boolean;
  problem?: string | null;
  opportunity?: string | null;
};

export const loopKeys = {
  all: (project: string) => ["projects", project, "loop"] as const,
  state: (project: string) => ["projects", project, "loop", "state"] as const,
  items: (project: string, filter: ItemsFilter) => ["projects", project, "loop", "items", filter] as const,
  item: (project: string, id: number) => ["projects", project, "loop", "item", id] as const,
  goals: (project: string) => ["projects", project, "loop", "goals"] as const,
  goalWork: (project: string, ref: string) => ["projects", project, "loop", "goals", ref, "work"] as const,
  goalList: (project: string) => ["projects", project, "goals"] as const,
  goal: (project: string, ref: string) => ["projects", project, "goals", ref] as const,
  board: (project: string) => ["projects", project, "loop", "board"] as const,
  baseline: (project: string, ref: string) => ["projects", project, "goals", ref, "baseline"] as const,
};

export const loopQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: loopKeys.state(project),
    queryFn: ({ signal }) => call(api().GET("/v1/projects/{project}/loop", { params: { path: { project } }, signal })),
  });

export const loopItemsQuery = (api: ApiSource, project: string, filter: ItemsFilter) =>
  queryOptions({
    queryKey: loopKeys.items(project, filter),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/projects/{project}/loop/items", {
          params: {
            path: { project },
            query: {
              limit: LOOP_ITEMS_LIMIT,
              ...(filter.state ? { state: filter.state } : {}),
              ...(filter.kind ? { kind: filter.kind } : {}),
              ...(filter.goal ? { goal: filter.goal } : {}),
              ...(filter.open ? { open: true } : {}),
              ...(filter.problem ? { problem: filter.problem } : {}),
              ...(filter.opportunity ? { opportunity: filter.opportunity } : {}),
            },
          },
          signal,
        }),
      ),
  });

export const loopItemQuery = (api: ApiSource, project: string, id: number) =>
  queryOptions({
    queryKey: loopKeys.item(project, id),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/loop/items/{item_id}", { params: { path: { project, item_id: id } }, signal })),
  });

export const loopGoalsQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: loopKeys.goals(project),
    queryFn: ({ signal }) => call(api().GET("/v1/projects/{project}/loop/goals", { params: { path: { project } }, signal })),
  });

export const goalWorkQuery = (api: ApiSource, project: string, ref: string) =>
  queryOptions({
    queryKey: loopKeys.goalWork(project, ref),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/loop/goals/{ref}/work", { params: { path: { project, ref } }, signal })),
  });

export const goalsQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: loopKeys.goalList(project),
    queryFn: ({ signal }) => call(api().GET("/v1/projects/{project}/goals", { params: { path: { project } }, signal })),
  });

export const goalQuery = (api: ApiSource, project: string, ref: string) =>
  queryOptions({
    queryKey: loopKeys.goal(project, ref),
    queryFn: ({ signal }) => call(api().GET("/v1/projects/{project}/goals/{ref}", { params: { path: { project, ref } }, signal })),
  });

export const decisionBoardQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: loopKeys.board(project),
    queryFn: ({ signal }) => call(api().GET("/v1/projects/{project}/decision-board", { params: { path: { project } }, signal })),
  });

export const baselineQuery = (api: ApiSource, project: string, ref: string) =>
  queryOptions({
    queryKey: loopKeys.baseline(project, ref),
    queryFn: ({ signal }) => call(api().GET("/v1/projects/{project}/goals/{ref}/baseline", { params: { path: { project, ref } }, signal })),
  });

export function runPageHref(project: string, id: number): Route {
  return `/p/${encodeURIComponent(project)}/runs/${id}` as Route;
}

export function canvasReadsKey(project: string) {
  return ["projects", project, "plugins", "x", "canvas"] as const;
}

export async function rejectProposals(api: ApiClient, project: string, slug: string, ids: number[], reason: string) {
  const headers = await csrfHeaders(api);
  const params = { path: { project, slug } };
  return call(api.POST("/v1/x/canvas/{project}/canvases/{slug}/proposals/reject", { params, body: { proposals: ids, reason }, headers }));
}

export async function setLoopEnabled(api: ApiClient, project: string, enabled: boolean, note: string) {
  const now = await call(api.GET("/v1/projects/{project}/policy", { params: { path: { project } } }));
  const policy = { ...now.policy };
  const loop = typeof policy.loop === "object" && policy.loop !== null ? (policy.loop as Record<string, unknown>) : {};
  policy.loop = { ...loop, enabled };
  return writePolicy(api, project, { policy, note, if_revision: now.revision });
}

export async function resumeLoop(api: ApiClient, project: string) {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/loop/resume", { params: { path: { project } }, headers }));
}

export async function confirmBaseline(api: ApiClient, project: string, ref: string) {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/goals/{ref}/baseline/confirm", { params: { path: { project, ref } }, headers }));
}
