import { queryOptions } from "@tanstack/react-query";
import type { Route } from "next";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { ApiSource } from "@/lib/queries";

import { type Spec, specBody, type SystemChecked, type SystemWritten } from "./systems";

export const systemKeys = {
  all: (project: string) => ["projects", project, "systems"] as const,
  list: (project: string) => ["projects", project, "systems", "list"] as const,
  one: (project: string, slug: string) => ["projects", project, "systems", "one", slug] as const,
  traces: (project: string, slug: string) => ["projects", project, "systems", "one", slug, "traces"] as const,
  trace: (project: string, slug: string, id: number) => ["projects", project, "systems", "one", slug, "traces", id] as const,
  metrics: (project: string, slug: string) => ["projects", project, "systems", "one", slug, "metrics"] as const,
};

export const TRACE_LIST_LIMIT = 50;
export const WORK_SUMMARY_HOURS = 24;

export const REVISION_CONFLICT = "revision_conflict";

export const systemsQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: systemKeys.list(project),
    queryFn: ({ signal }) => call(api().GET("/v1/projects/{project}/systems", { params: { path: { project } }, signal })),
    staleTime: 15_000,
  });

export const systemQuery = (api: ApiSource, project: string, slug: string) =>
  queryOptions({
    queryKey: systemKeys.one(project, slug),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/systems/{slug}", { params: { path: { project, slug } }, signal })),
  });

export const systemTracesQuery = (api: ApiSource, project: string, slug: string, limit = TRACE_LIST_LIMIT) =>
  queryOptions({
    queryKey: systemKeys.traces(project, slug),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/projects/{project}/systems/{slug}/traces", { params: { path: { project, slug }, query: { limit } }, signal }),
      ),
  });

export const systemTraceQuery = (api: ApiSource, project: string, slug: string, id: number) =>
  queryOptions({
    queryKey: systemKeys.trace(project, slug, id),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/projects/{project}/systems/{slug}/traces/{trace_id}", {
          params: { path: { project, slug, trace_id: id } },
          signal,
        }),
      ),
  });

export const systemMetricsQuery = (api: ApiSource, project: string, slug: string) =>
  queryOptions({
    queryKey: systemKeys.metrics(project, slug),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/systems/{slug}/metrics", { params: { path: { project, slug } }, signal })),
  });

export const systemWorkSummaryQuery = (api: ApiSource, project: string, slug: string, hours = WORK_SUMMARY_HOURS) =>
  queryOptions({
    queryKey: [...systemKeys.metrics(project, slug), "work", hours] as const,
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/projects/{project}/systems/{slug}/work/summary", { params: { path: { project, slug }, query: { hours } }, signal }),
      ),
  });

export function systemTraceStreamPath(project: string, slug: string, after: string | null): string {
  const path = `/v1/projects/${encodeURIComponent(project)}/systems/${encodeURIComponent(slug)}/traces/stream`;
  return after ? `${path}?after=${encodeURIComponent(after)}` : path;
}

export function systemsHref(project: string): Route {
  return `/p/${encodeURIComponent(project)}/systems` as Route;
}

export function systemHref(project: string, slug: string): Route {
  return `${systemsHref(project)}/${encodeURIComponent(slug)}` as Route;
}

export function systemObserveHref(project: string, slug: string, work?: number | null): Route {
  return `${systemHref(project, slug)}?mode=observe${work ? `&work=${work}` : ""}` as Route;
}

export function systemOpsHref(project: string, slug: string): Route {
  return `${systemHref(project, slug)}?mode=ops` as Route;
}

export function systemTraceHref(project: string, slug: string, id: number): Route {
  return `${systemHref(project, slug)}/traces/${id}` as Route;
}

export async function validateSystem(api: ApiClient, project: string, spec: Spec, slug: string | null, signal?: AbortSignal): Promise<SystemChecked> {
  const headers = await csrfHeaders(api);
  return call(
    api.POST("/v1/projects/{project}/systems/validate", {
      params: { path: { project } },
      body: { spec: specBody(spec), ...(slug ? { slug } : {}) },
      headers,
      signal,
    }),
  );
}

export async function putSystem(api: ApiClient, project: string, slug: string, spec: Spec, ifRevision: number | null): Promise<SystemWritten> {
  const headers = await csrfHeaders(api);
  return call(
    api.PUT("/v1/projects/{project}/systems/{slug}", {
      params: { path: { project, slug } },
      body: { spec: specBody(spec), ...(ifRevision ? { if_revision: ifRevision } : {}) },
      headers,
    }),
  );
}

export async function sandboxSystem(api: ApiClient, project: string, slug: string, sandboxed: boolean) {
  const headers = await csrfHeaders(api);
  return call(
    api.PUT("/v1/projects/{project}/systems/{slug}/sandbox", { params: { path: { project, slug } }, body: { sandboxed }, headers }),
  );
}
