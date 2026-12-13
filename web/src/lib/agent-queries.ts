import { queryOptions } from "@tanstack/react-query";
import type { Route } from "next";

import type { Agent, AgentCreate, AgentEdit } from "@/lib/agents";
import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { ApiSource } from "@/lib/queries";

export const agentKeys = {
  all: (project: string) => ["projects", project, "agents"] as const,
  list: (project: string) => ["projects", project, "agents", "list"] as const,
  one: (project: string, handle: string) => ["projects", project, "agents", "one", handle] as const,
  versions: (project: string, handle: string) => ["projects", project, "agents", "one", handle, "versions"] as const,
};

export const agentsQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: agentKeys.list(project),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/agents", { params: { path: { project }, query: { deleted: true } }, signal })),
    staleTime: 30_000,
  });

export const agentQuery = (api: ApiSource, project: string, handle: string) =>
  queryOptions({
    queryKey: agentKeys.one(project, handle),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/agents/{handle}", { params: { path: { project, handle } }, signal })),
  });

export const agentVersionsQuery = (api: ApiSource, project: string, handle: string) =>
  queryOptions({
    queryKey: agentKeys.versions(project, handle),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/agents/{handle}/versions", { params: { path: { project, handle } }, signal })),
  });

export function agentsHref(project: string): Route {
  return `/p/${encodeURIComponent(project)}/agents` as Route;
}

export function agentHref(project: string, handle: string): Route {
  return `${agentsHref(project)}/${encodeURIComponent(handle)}` as Route;
}

export async function createAgent(api: ApiClient, project: string, body: AgentCreate): Promise<Agent> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/agents", { params: { path: { project } }, body, headers }));
}

export async function editAgent(api: ApiClient, project: string, handle: string, body: AgentEdit): Promise<Agent> {
  const headers = await csrfHeaders(api);
  return call(api.PATCH("/v1/projects/{project}/agents/{handle}", { params: { path: { project, handle } }, body, headers }));
}

export async function deleteAgent(api: ApiClient, project: string, handle: string): Promise<Agent> {
  const headers = await csrfHeaders(api);
  return call(api.DELETE("/v1/projects/{project}/agents/{handle}", { params: { path: { project, handle } }, headers }));
}

export async function putAvatar(api: ApiClient, project: string, handle: string, data: string): Promise<Agent> {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/projects/{project}/agents/{handle}/avatar", { params: { path: { project, handle } }, body: { data }, headers }));
}

export async function deleteAvatar(api: ApiClient, project: string, handle: string): Promise<Agent> {
  const headers = await csrfHeaders(api);
  return call(api.DELETE("/v1/projects/{project}/agents/{handle}/avatar", { params: { path: { project, handle } }, headers }));
}

export const agentPoolQuery = (api: ApiSource, pool: string) =>
  queryOptions({
    queryKey: ["projects", "agent-pool", pool.toLowerCase()] as const,
    queryFn: ({ signal }) => call(api().GET("/v1/worker-pools/{name}", { params: { path: { name: pool } }, signal })),
  });

export async function sandboxAgent(api: ApiClient, project: string, handle: string, sandboxed: boolean): Promise<Agent> {
  const headers = await csrfHeaders(api);
  return call(
    api.PUT("/v1/projects/{project}/agents/{handle}/sandbox", { params: { path: { project, handle } }, body: { sandboxed }, headers }),
  );
}
