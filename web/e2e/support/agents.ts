import { call } from "../../src/lib/api/client";
import type { components } from "../../src/lib/api/schema";

import { ACCOUNT_POOL, type Account } from "./hub";
import { apiOf } from "./memories";

export type Agent = components["schemas"]["Agent"];
export type AgentCreate = components["schemas"]["AgentCreate"];

export const PIXEL_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
  "base64",
);

export type AgentInput = Omit<AgentCreate, "description" | "instructions"> & Partial<Pick<AgentCreate, "description" | "instructions">>;

export async function createAgentByApi(admin: Account, project: string, input: AgentInput): Promise<Agent> {
  const api = await apiOf(admin);
  const body: AgentCreate = { description: "", instructions: "", ...input };
  const agent = await call(api.POST("/v1/projects/{project}/agents", { params: { path: { project } }, body }));
  return call(
    api.PUT("/v1/projects/{project}/agents/{handle}/account-pool", {
      params: { path: { project, handle: agent.handle } },
      body: { account_pool: ACCOUNT_POOL },
    }),
  );
}

export async function agentOf(account: Account, project: string, handle: string): Promise<Agent> {
  const api = await apiOf(account);
  return call(api.GET("/v1/projects/{project}/agents/{handle}", { params: { path: { project, handle } } }));
}

export async function putAvatarByApi(admin: Account, project: string, handle: string, image: Buffer = PIXEL_PNG): Promise<Agent> {
  const api = await apiOf(admin);
  return call(
    api.PUT("/v1/projects/{project}/agents/{handle}/avatar", {
      params: { path: { project, handle } },
      body: { data: image.toString("base64") },
    }),
  );
}

export function agentsPath(project: string): string {
  return `/p/${project}/agents`;
}

export function agentPath(project: string, handle: string): string {
  return `${agentsPath(project)}/${handle}`;
}

export type AgentAccount = components["schemas"]["AgentAccount"];
export type AgentAccountWrite = components["schemas"]["AgentAccountWrite"];

export async function putAgentAccountByApi(admin: Account, project: string, handle: string, name: string, body: AgentAccountWrite): Promise<AgentAccount> {
  const api = await apiOf(admin);
  return call(api.PUT("/v1/projects/{project}/agents/{handle}/accounts/{name}", { params: { path: { project, handle, name } }, body }));
}

export async function agentAccountsOf(account: Account, project: string, handle: string): Promise<AgentAccount[]> {
  const api = await apiOf(account);
  return call(api.GET("/v1/projects/{project}/agents/{handle}/accounts", { params: { path: { project, handle } } }));
}

export async function poolAccountsOf(admin: Account, project: string, accounts: string[], { handle = project, pool = "mine" }: { handle?: string; pool?: string } = {}): Promise<void> {
  const api = await apiOf(admin);
  await call(api.POST("/v1/projects/{project}/account-pools", { params: { path: { project } }, body: { name: pool, strategy: "round-robin", cooldown_seconds: 3600, failover: true, max_failovers: 3, hard_reserve_pct: 10, five_hour_ceiling_pct: 90 } }));
  for (const name of accounts) {
    await call(api.PUT("/v1/projects/{project}/account-pools/{pool}/accounts", { params: { path: { project, pool } }, body: { name } }));
  }
  await call(api.PUT("/v1/projects/{project}/agents/{handle}/account-pool", { params: { path: { project, handle } }, body: { account_pool: pool } }));
}
