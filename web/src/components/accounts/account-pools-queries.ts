import { queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

import { accountKeys, DEFAULT_POLICY } from "./queries";

export type AccountPool = components["schemas"]["AccountPool"];
export type PoolAccount = components["schemas"]["PoolAccount"];
export type PoolPolicy = components["schemas"]["PoolPolicy"];
export type AccessAsk = components["schemas"]["AccessAsk"];
export type AccessCheck = components["schemas"]["AccessCheck"];

export const accountPoolKeys = {
  all: [...accountKeys.all, "account-pools"] as const,
  of: (project: string) => [...accountKeys.all, "account-pools", project] as const,
};

export const accountPoolsQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: accountPoolKeys.of(project),
    queryFn: ({ signal }) => call(api().GET("/v1/projects/{project}/account-pools", { params: { path: { project } }, signal })),
    refetchInterval: 30_000,
  });

export async function createAccountPool(api: ApiClient, project: string, name: string) {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/account-pools", { params: { path: { project } }, body: { name, ...DEFAULT_POLICY }, headers }));
}

export async function deleteAccountPool(api: ApiClient, project: string, pool: string): Promise<void> {
  const headers = await csrfHeaders(api);
  await call(api.DELETE("/v1/projects/{project}/account-pools/{pool}", { params: { path: { project, pool } }, headers }));
}

export async function addPoolAccount(api: ApiClient, project: string, pool: string, name: string, agent: string | null) {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/projects/{project}/account-pools/{pool}/accounts", { params: { path: { project, pool } }, body: { name, agent }, headers }));
}

export async function removePoolAccount(api: ApiClient, project: string, pool: string, secretId: number) {
  const headers = await csrfHeaders(api);
  return call(api.DELETE("/v1/projects/{project}/account-pools/{pool}/accounts/{secret_id}", { params: { path: { project, pool, secret_id: secretId } }, headers }));
}

export async function attachAccountPool(api: ApiClient, project: string, handle: string, pool: string | null) {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/projects/{project}/agents/{handle}/account-pool", { params: { path: { project, handle } }, body: { account_pool: pool }, headers }));
}

export async function setPoolPolicy(api: ApiClient, project: string, pool: string, body: PoolPolicy) {
  const headers = await csrfHeaders(api);
  return call(api.PATCH("/v1/projects/{project}/account-pools/{pool}", { params: { path: { project, pool } }, body, headers }));
}

export async function checkAccess(api: ApiClient, project: string, body: AccessAsk): Promise<AccessCheck> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/access-check", { params: { path: { project } }, body, headers }));
}
