import { queryOptions } from "@tanstack/react-query";
import type { Route } from "next";

import { call } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

type Schemas = components["schemas"];

// The decisions a plan run's agent asks its owner (docs/notifications.md); the inbox answers them.

export type Decision = Schemas["Decision"];
export type DecisionList = Schemas["DecisionList"];

export function decisionHref(id: number): Route {
  return `/inbox?decision=${id}` as Route;
}

export function decisionAnchor(id: number): string {
  return `run-decision-${id}`;
}

export const MAX_OPEN_DECISIONS = 20;

export const openDecisionsQuery = (api: ApiSource, project: string, runId: number) =>
  queryOptions({
    queryKey: ["projects", project, "decisions", { run: runId, state: "open" }] as const,
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/projects/{project}/decisions", {
          params: { path: { project }, query: { state: ["open"], run_id: runId, limit: MAX_OPEN_DECISIONS } },
          signal,
        }),
      ),
  });

const MAX_CHAT_DECISIONS = 200;

export const runDecisionsQuery = (api: ApiSource, project: string, runId: number) =>
  queryOptions({
    queryKey: ["projects", project, "decisions", { run: runId }] as const,
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/projects/{project}/decisions", {
          params: { path: { project }, query: { run_id: runId, limit: MAX_CHAT_DECISIONS } },
          signal,
        }),
      ),
  });
