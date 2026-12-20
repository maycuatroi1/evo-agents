import { randomBytes, randomInt } from "node:crypto";

import { createApiClient, type ApiClient, call } from "../../src/lib/api/client";
import type { components } from "../../src/lib/api/schema";

import { ADMIN_LOGIN, API_URL, DEPLOYED_BASE_URL, STACK_URL } from "./env";

export type Account = { login: string; id: number };
export type Registration = components["schemas"]["Registration"];
export type Repo = components["schemas"]["Repo"];
export type Role = "reader" | "writer" | "admin";

export const LEVELS = ["public", "internal", "customer", "secret"];

export const ACCOUNT_POOL = "e2e-accounts";

export const ADMIN_GITHUB_ID = 90_000_001;

export const ADMIN_ACCOUNT: Account = { login: ADMIN_LOGIN, id: ADMIN_GITHUB_ID };

export function uniqueName(prefix: string): string {
  return `e2e-${prefix}-${randomBytes(4).toString("hex")}`;
}

export function newAccount(prefix = "user"): Account {
  return { login: uniqueName(prefix), id: randomInt(10_000_000, 2_000_000_000) };
}

async function stack<T>(path: string, body: unknown): Promise<T> {
  const response = await fetch(`${STACK_URL}${path}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`hub_stack ${path}: ${response.status} ${await response.text()}`);
  return (await response.json()) as T;
}

export async function machineToken(account: Account): Promise<string> {
  const { token } = await stack<{ token: string }>("/github/token", account);
  const api = createApiClient({ baseUrl: API_URL });
  const signed = await call(api.POST("/v1/auth/github", { body: { github_token: token, host: "playwright" } }));
  return signed.token;
}

export async function idleMachineToken(account: Account, days: number): Promise<number> {
  const { token } = await stack<{ token: string }>("/github/token", account);
  const api = createApiClient({ baseUrl: API_URL });
  const signed = await call(api.POST("/v1/auth/github", { body: { github_token: token, host: "playwright" } }));
  await stack("/tokens/idle", { token_id: signed.token_id, days });
  return signed.token_id;
}

export function bearerClient(token: string): ApiClient {
  return createApiClient({ baseUrl: API_URL, headers: { authorization: `Bearer ${token}` } });
}

export function registration(overrides: Partial<Registration> = {}): Registration {
  return {
    levels: LEVELS,
    locations: ["any", "domestic-only"],
    default_label: { level: "internal", integrity: "U" },
    sinks: [
      { id: "hub", kind: "hub", clearance: { level: "internal" } },
      { id: "claude-code", kind: "agent-session", clearance: { level: "customer", location: "domestic-only" } },
    ],
    repos: [{ name: "api", origin: "https://github.com/example-org/api", default_branch: "main", path: "api" }],
    harness: { name: "example-harness", workspace: "~/work", path: "example-harness" },
    ...overrides,
  };
}

let adminPoolAccount: Promise<string> | null = null;

export class HubAdmin {
  private client: Promise<ApiClient> | null = null;

  private api(): Promise<ApiClient> {
    if (DEPLOYED_BASE_URL) throw new Error("seeding needs the local stack; a @deployed spec cannot seed");
    this.client ??= machineToken({ login: ADMIN_LOGIN, id: ADMIN_GITHUB_ID }).then(bearerClient);
    return this.client;
  }

  async registerProject(name: string, overrides: Partial<Registration> = {}): Promise<void> {
    const api = await this.api();
    await call(api.PUT("/v1/projects/{project}", { params: { path: { project: name } }, body: registration(overrides) }));
    await this.giveAccountPool(name);
  }

  async addRepo(project: string, repo: Repo): Promise<void> {
    const api = await this.api();
    const held = await call(api.GET("/v1/projects/{project}", { params: { path: { project } } }));
    if (!held.harness) throw new Error(`project ${project} was registered without its harness paths`);
    const body: Registration = {
      levels: held.levels,
      locations: held.locations,
      default_label: held.default_label as Registration["default_label"],
      sinks: held.sinks,
      repos: [...held.repos.filter((listed) => listed.name !== repo.name), repo],
      harness: held.harness,
    };
    await call(api.PUT("/v1/projects/{project}", { params: { path: { project } }, body }));
  }

  async giveAccountPool(project: string, handle: string = project): Promise<void> {
    const api = await this.api();
    const pool = { project, pool: ACCOUNT_POOL };
    const held = await api.GET("/v1/projects/{project}/account-pools/{pool}", { params: { path: pool } });
    if (held.response.status === 404) {
      const account = await this.poolAccount();
      await call(api.POST("/v1/projects/{project}/account-pools", { params: { path: { project } }, body: { name: ACCOUNT_POOL, strategy: "round-robin", cooldown_seconds: 3600, failover: true, max_failovers: 3, hard_reserve_pct: 10, five_hour_ceiling_pct: 90 } }));
      await call(api.PUT("/v1/projects/{project}/account-pools/{pool}/accounts", { params: { path: pool }, body: { name: account } }));
    } else if (!held.response.ok) {
      throw new Error(`GET the account pool ${ACCOUNT_POOL} of ${project}: ${held.response.status}`);
    }
    await call(api.PUT("/v1/projects/{project}/agents/{handle}/account-pool", { params: { path: { project, handle } }, body: { account_pool: ACCOUNT_POOL } }));
  }

  private poolAccount(): Promise<string> {
    adminPoolAccount ??= this.makePoolAccount().catch((error: unknown) => {
      adminPoolAccount = null;
      throw error;
    });
    return adminPoolAccount;
  }

  private async makePoolAccount(): Promise<string> {
    const api = await this.api();
    const home = uniqueName("pools");
    await call(api.PUT("/v1/projects/{project}", { params: { path: { project: home } }, body: registration() }));
    await this.grant(home, ADMIN_LOGIN, "writer", "internal");
    const name = uniqueName("claude");
    const value = `e2e-pool-${randomBytes(12).toString("hex")}`;
    await call(api.PUT("/v1/secrets/{name}", { params: { path: { name } }, body: { kind: "env", env_var: "CLAUDE_CODE_OAUTH_TOKEN", projects: [home], value } }));
    return name;
  }

  async grant(project: string, login: string, role: Role, maxLevel: string): Promise<void> {
    const api = await this.api();
    await call(
      api.PUT("/v1/admin/projects/{project}/grants/{login}", {
        params: { path: { project, login } },
        body: { role, max_level: maxLevel },
      }),
    );
  }

  async invite(body: components["schemas"]["InviteRequest"]): Promise<components["schemas"]["InviteCreated"]> {
    const api = await this.api();
    return call(api.POST("/v1/admin/invites", { body }));
  }

  async pruneKg(project: string, keep: number) {
    const api = await this.api();
    return call(api.POST("/v1/admin/kg/prune", { body: { project, keep, dry_run: false, graph_files: false } }));
  }
}
