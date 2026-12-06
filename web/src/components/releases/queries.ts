import { keepPreviousData, queryOptions } from "@tanstack/react-query";
import type { Route } from "next";

import { projectHref } from "@/components/shell/nav";
import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

type Schemas = components["schemas"];
export type ReleaseStatus = Schemas["ReleaseStatus"];
export type ReleaseSchedule = Schemas["ReleaseSchedule"];
export type ReleaseCheck = Schemas["ReleaseCheck"];
export type ReleaseCycle = Schemas["ReleaseCycle"];
export type ReleaseCycleRun = Schemas["ReleaseCycleRun"];
export type ReleaseTag = Schemas["ReleaseTag"];
export type ReleaseCycleList = Schemas["ReleaseCycleList"];
export type CheckOutcome = ReleaseCheck["outcome"];
export type CiState = ReleaseTag["ci_state"];
export type CycleState = ReleaseCycle["state"];
export type StopCause = NonNullable<ReleaseCycle["stop_cause"]>;

export const RELEASES_LIVE_MS = 10_000;
export const RELEASES_IDLE_MS = 60_000;
export const CYCLES_PAGE = 20;

export const releaseKeys = {
  all: (project: string) => ["projects", project, "releases"] as const,
  status: (project: string) => ["projects", project, "releases", "status"] as const,
  cycles: (project: string, offset: number) => ["projects", project, "releases", "cycles", offset] as const,
};

export const RELEASES_SEGMENT = "releases";

export function releasesHref(project: string): Route {
  return projectHref(project, RELEASES_SEGMENT);
}

export function runHref(project: string, id: number): Route {
  return projectHref(project, `runs/${id}`);
}

export function inFlight(cycle: ReleaseCycle | null | undefined): boolean {
  if (!cycle || cycle.state !== "open") return false;
  const ended = new Set(["done", "failed", "lost", "cancelled"]);
  return cycle.runs.some((run) => !ended.has(run.state)) || cycle.tags.some((tag) => tag.ci_state === "pending" || tag.ci_state === "running");
}

export const releaseStatusQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: releaseKeys.status(project),
    queryFn: ({ signal }) => call(api().GET("/v1/projects/{project}/releases", { params: { path: { project } }, signal })),
    refetchInterval: (query) => (inFlight(query.state.data?.cycle) ? RELEASES_LIVE_MS : RELEASES_IDLE_MS),
  });

export const endedCyclesQuery = (api: ApiSource, project: string, offset = 0) =>
  queryOptions({
    queryKey: releaseKeys.cycles(project, offset),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/projects/{project}/releases/cycles", {
          params: { path: { project }, query: { limit: CYCLES_PAGE, offset } },
          signal,
        }),
      ),
    placeholderData: keepPreviousData, // the page shown stays on screen while the next one loads
    refetchInterval: RELEASES_IDLE_MS,
  });

// Writes, each with the session's X-Evo-CSRF header.

export async function pauseRelease(api: ApiClient, project: string): Promise<ReleaseStatus> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/releases/pause", { params: { path: { project } }, headers }));
}

export async function resumeRelease(api: ApiClient, project: string): Promise<ReleaseStatus> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/releases/resume", { params: { path: { project } }, headers }));
}

export async function runReleaseCheck(api: ApiClient, project: string): Promise<ReleaseCheck> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/releases/run", { params: { path: { project } }, headers }));
}
