import { queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

import { accountKeys } from "./queries";

type Schemas = components["schemas"];
export type AgentAccount = Schemas["AgentAccount"];
export type ListedAgentAccount = Schemas["ListedAgentAccount"];
export type AgentAccountWrite = Schemas["AgentAccountWrite"];
export type AgentAccountChange = Schemas["AgentAccountChange"];

export const MAX_AGENT_ACCOUNT_WORKERS = 100;
export const MAX_ACCOUNTS_PER_AGENT = 50;

export const agentAccountKeys = {
  all: [...accountKeys.all, "agent-accounts"] as const,
  everywhere: [...accountKeys.all, "agent-accounts", "everywhere"] as const,
  of: (project: string, handle: string) => [...accountKeys.all, "agent-accounts", "of", project, handle] as const,
};

export const agentAccountsQuery = (api: ApiSource, project: string, handle: string) =>
  queryOptions({
    queryKey: agentAccountKeys.of(project, handle),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/agents/{handle}/accounts", { params: { path: { project, handle } }, signal })),
    refetchInterval: 30_000,
  });

export const allAgentAccountsQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: agentAccountKeys.everywhere,
    queryFn: ({ signal }) => call(api().GET("/v1/agent-accounts", { signal })),
    refetchInterval: 30_000,
  });

// Writes, each with the session's X-Evo-CSRF header.

type Target = { project: string; handle: string; name: string };

export async function putAgentAccount(api: ApiClient, { project, handle, name }: Target, body: AgentAccountWrite) {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/projects/{project}/agents/{handle}/accounts/{name}", { params: { path: { project, handle, name } }, body, headers }));
}

export async function changeAgentAccount(api: ApiClient, { project, handle, name }: Target, body: AgentAccountChange) {
  const headers = await csrfHeaders(api);
  return call(api.PATCH("/v1/projects/{project}/agents/{handle}/accounts/{name}", { params: { path: { project, handle, name } }, body, headers }));
}

export async function deleteAgentAccount(api: ApiClient, { project, handle, name }: Target): Promise<void> {
  const headers = await csrfHeaders(api);
  await call(api.DELETE("/v1/projects/{project}/agents/{handle}/accounts/{name}", { params: { path: { project, handle, name } }, headers }));
}
