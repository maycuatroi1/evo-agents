import { queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

type Schemas = components["schemas"];
export type Account = Schemas["Account"];
export type SharedAccount = Schemas["SharedAccount"];
export type AccountState = Account["state"];
export type AccountFigures = Omit<Account, "projects" | "auth" | "shares" | "cost_by_principal" | "pools"> & Partial<Pick<Account, "auth">>;
export type AccountUsage = NonNullable<Account["last_usage"]>;
export type AccountChange = Schemas["AccountChange"];
export type AccountPolicy = Schemas["AccountPolicy"];
export type AccountPolicyWrite = Schemas["AccountPolicyWrite"];
export type Strategy = AccountPolicy["strategy"];

export const STRATEGIES = ["round-robin", "weighted-round-robin", "fill-first", "quota-pacing"] as const satisfies readonly Strategy[];
export const MAX_WEIGHT = 1000;
export const MAX_PRIORITY = 1000;
export const MIN_COOLDOWN_SECONDS = 60;
export const MAX_COOLDOWN_SECONDS = 7 * 24 * 3600;
export const MAX_FAILOVERS = 20;
export const DEFAULT_POLICY: AccountPolicyWrite = {
  strategy: "round-robin",
  cooldown_seconds: 3600,
  failover: true,
  max_failovers: 3,
  hard_reserve_pct: 10,
  five_hour_ceiling_pct: 90,
};

export const CLAUDE_TOKEN_VAR = "CLAUDE_CODE_OAUTH_TOKEN";

export const accountKeys = {
  all: ["accounts"] as const,
  list: ["accounts", "list"] as const,
  policies: ["accounts", "policies"] as const,
  secrets: ["accounts", "secrets"] as const,
  workers: ["accounts", "workers"] as const,
  pools: ["accounts", "pools"] as const,
  shared: ["accounts", "shared"] as const,
};

export const accountListQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: accountKeys.list,
    queryFn: ({ signal }) => call(api().GET("/v1/accounts", { signal })),
    refetchInterval: 30_000,
  });

export const RUNS_PAGE = 50;
export type AccountRun = components["schemas"]["AccountRun"];

export const accountQuery = (api: ApiSource, name: string) =>
  queryOptions({
    queryKey: [...accountKeys.all, "one", name] as const,
    queryFn: ({ signal }) => call(api().GET("/v1/accounts/{name}", { params: { path: { name } }, signal })),
    refetchInterval: 30_000,
  });

export const accountRunsQuery = (api: ApiSource, name: string, offset: number) =>
  queryOptions({
    queryKey: [...accountKeys.all, "runs", name, offset] as const,
    queryFn: ({ signal }) => call(api().GET("/v1/accounts/{name}/runs", { params: { path: { name }, query: { limit: RUNS_PAGE, offset } }, signal })),
  });

export const sharedAccountListQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: accountKeys.shared,
    queryFn: ({ signal }) => call(api().GET("/v1/shared-accounts", { signal })),
    refetchInterval: 30_000,
  });

export const policiesQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: accountKeys.policies,
    queryFn: ({ signal }) => call(api().GET("/v1/account-policies", { signal })),
  });

export async function changeAccount(api: ApiClient, name: string, body: AccountChange): Promise<Account> {
  const headers = await csrfHeaders(api);
  return call(api.PATCH("/v1/accounts/{name}", { params: { path: { name } }, body, headers }));
}

export async function putPolicy(api: ApiClient, project: string, body: AccountPolicyWrite): Promise<AccountPolicy> {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/account-policies/{project}", { params: { path: { project } }, body, headers }));
}

export async function deletePolicy(api: ApiClient, project: string): Promise<void> {
  const headers = await csrfHeaders(api);
  await call(api.DELETE("/v1/account-policies/{project}", { params: { path: { project } }, headers }));
}
