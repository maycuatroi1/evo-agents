import { queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

import { LIVE_REFRESH_MS, type RequestedRuntime, type Run, runKey } from "./queries";

type Schemas = components["schemas"];
export type Account = Schemas["Account"];
export type SharedAccount = Schemas["SharedAccount"];
export type RerunRequest = Schemas["Rerun"];
export type RunAccount = Schemas["RunAccount"];
export type RunAccountEvent = Schemas["RunAccountEvent"];

export const BY_RULES = "";
export const KEEP = "=keep";

export const accountsQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: ["accounts"] as const,
    queryFn: ({ signal }) => call(api().GET("/v1/accounts", { signal })),
    staleTime: 30_000,
  });

export const sharedAccountsQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: ["accounts", "shared"] as const,
    queryFn: ({ signal }) => call(api().GET("/v1/shared-accounts", { signal })),
    staleTime: 30_000,
  });

export const runAccountsQuery = (api: ApiSource, project: string, id: number, active: boolean) =>
  queryOptions({
    queryKey: [...runKey(project, id), "accounts"] as const,
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/runs/{run_id}/accounts", { params: { path: { project, run_id: id } }, signal })),
    refetchInterval: active ? LIVE_REFRESH_MS : false,
  });

export function projectAccounts(accounts: Account[], project: string): Account[] {
  return accounts.filter((account) => account.projects.includes(project)).sort((a, b) => a.name.localeCompare(b.name));
}

export function projectSharedAccounts(accounts: SharedAccount[], project: string): SharedAccount[] {
  return accounts
    .filter((account) => account.projects.includes(project))
    .sort((a, b) => a.owner.localeCompare(b.owner) || a.name.localeCompare(b.name));
}

const SIGN_IN: Record<RequestedRuntime, readonly string[]> = {
  any: ["CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"],
  "claude-code": ["CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"],
  codex: ["OPENAI_API_KEY", "CODEX_API_KEY"],
  opencode: [],
};

export function pickAccount(accounts: Account[], project: string, runtime: RequestedRuntime, worker: string | null): string {
  const variables = SIGN_IN[runtime];
  const ready = projectAccounts(accounts, project).filter(
    (account) =>
      account.state === "ready" &&
      variables.includes(account.env_var) &&
      (account.workers.length === 0 || (worker !== null && account.workers.includes(worker))),
  );
  ready.sort((a, b) => a.priority - b.priority || (a.last_leased_at ?? "").localeCompare(b.last_leased_at ?? "") || a.name.localeCompare(b.name));
  return ready[0]?.name ?? BY_RULES;
}

export function accountField(choice: string): { account?: string } {
  return choice === BY_RULES || choice === KEEP ? {} : { account: choice };
}

export function rerunBody(choice: string): RerunRequest | undefined {
  if (choice === KEEP) return undefined;
  return choice === BY_RULES ? { account_by_rule: true } : { account: choice, account_by_rule: false };
}

export async function rerunRun(api: ApiClient, project: string, id: number, choice: string): Promise<Run> {
  const headers = await csrfHeaders(api);
  const params = { path: { project, run_id: id } };
  return call(api.POST("/v1/projects/{project}/runs/{run_id}/rerun", { params, body: rerunBody(choice), headers }));
}
