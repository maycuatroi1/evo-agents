import type { CapacityPool } from "@/components/live/capacity-model";

import type { ListedAgentAccount } from "./agent-queries";
import type { Notification, Secret } from "./overview-queries";
import type { Account } from "./queries";

type Provider = Account["provider"];

const DAY_MS = 24 * 3600 * 1000;
export const ENDS_WITHIN_DAYS = 30;
export const STALE_USAGE_DAYS = 7;
export const CREDENTIAL_NOTICE = "credential_expiry";

export type OverviewFigures = {
  spend7d: number;
  claudeReady: number;
  claudeTotal: number;
  ending: number;
  personal: number;
};

export type CredentialSpend = { name: string; provider: Provider; runs7d: number; cost7d: number };
export type MemberSpend = { principal: string | null; runs7d: number; cost7d: number };
export type PoolQuota = { id: string; provider: string; accounts: number; ready: number; remaining: number | null; resetsAt: string | null };

export type Cleanup =
  | { kind: "personal"; key: string; count: number }
  | { kind: "staleUsage"; key: string; account: string; since: string | null }
  | { kind: "noPool"; key: string; project: string }
  | { kind: "pausedAgent"; key: string; project: string; handle: string; account: string };

export type ProjectPools = { project: string; agents: number; pools: number };

const models = (accounts: readonly Account[]) => accounts.filter((account) => account.category === "model");

export const personalSecrets = (secrets: readonly Secret[]) => secrets.filter((secret) => secret.projects.length === 0);

export function credentialItems(list: readonly Notification[]): Notification[] {
  return list.filter((item) => item.notice_kind === CREDENTIAL_NOTICE && item.item_state === "open");
}

export function overviewFigures(accounts: readonly Account[], secrets: readonly Secret[], now: number): OverviewFigures {
  const model = models(accounts);
  const claude = model.filter((account) => account.provider === "claude");
  const horizon = now + ENDS_WITHIN_DAYS * DAY_MS;
  const ending = new Set<string>();
  for (const secret of secrets) {
    if (secret.expires_at && Date.parse(secret.expires_at) <= horizon) ending.add(secret.name);
  }
  for (const account of accounts) {
    if (account.state === "expired" || account.state === "needs-relogin") ending.add(account.name);
  }
  return {
    spend7d: model.reduce((sum, account) => sum + (account.cost_7d_usd ?? 0), 0),
    claudeReady: claude.filter((account) => account.state === "ready").length,
    claudeTotal: claude.length,
    ending: ending.size,
    personal: personalSecrets(secrets).length,
  };
}

export function spendByCredential(accounts: readonly Account[]): CredentialSpend[] {
  return models(accounts)
    .filter((account) => account.runs_7d > 0 || (account.cost_7d_usd ?? 0) > 0)
    .map((account) => ({ name: account.name, provider: account.provider, runs7d: account.runs_7d, cost7d: account.cost_7d_usd ?? 0 }))
    .sort((a, b) => b.cost7d - a.cost7d || b.runs7d - a.runs7d || a.name.localeCompare(b.name));
}

export function spendByMember(accounts: readonly Account[]): MemberSpend[] {
  const byPrincipal = new Map<string | null, MemberSpend>();
  for (const account of models(accounts)) {
    for (const row of account.cost_by_principal) {
      const seen = byPrincipal.get(row.principal) ?? { principal: row.principal, runs7d: 0, cost7d: 0 };
      byPrincipal.set(row.principal, { ...seen, runs7d: seen.runs7d + row.runs_7d, cost7d: seen.cost7d + row.cost_7d_usd });
    }
  }
  return [...byPrincipal.values()]
    .filter((row) => row.runs7d > 0 || row.cost7d > 0)
    .sort((a, b) => b.cost7d - a.cost7d || b.runs7d - a.runs7d || (a.principal ?? "").localeCompare(b.principal ?? ""));
}

export function poolQuotas(pools: readonly CapacityPool[]): PoolQuota[] {
  return pools
    .map((pool) => ({
      id: pool.id,
      provider: pool.provider,
      accounts: pool.accounts,
      ready: pool.ready,
      remaining: pool.weekly ? Math.max(0, 100 - pool.weekly.percent) : null,
      resetsAt: pool.weekly?.resets_at ?? null,
    }))
    .sort((a, b) => (a.remaining ?? 101) - (b.remaining ?? 101) || a.id.localeCompare(b.id));
}

export function cleanupRows({
  accounts,
  secrets,
  agentAccounts,
  projects,
  now,
}: {
  accounts: readonly Account[];
  secrets: readonly Secret[];
  agentAccounts: readonly ListedAgentAccount[];
  projects: readonly ProjectPools[];
  now: number;
}): Cleanup[] {
  const rows: Cleanup[] = [];
  const personal = personalSecrets(secrets).length;
  if (personal > 0) rows.push({ kind: "personal", key: "personal", count: personal });
  const staleBefore = now - STALE_USAGE_DAYS * DAY_MS;
  for (const account of models(accounts)) {
    if (account.provider !== "claude" || account.state === "paused") continue;
    if (account.last_usage_at !== null && Date.parse(account.last_usage_at) >= staleBefore) continue;
    rows.push({ kind: "staleUsage", key: `stale:${account.name}`, account: account.name, since: account.last_usage_at });
  }
  for (const project of projects) {
    if (project.agents > 0 && project.pools === 0) rows.push({ kind: "noPool", key: `pool:${project.project}`, project: project.project });
  }
  for (const account of agentAccounts) {
    if (account.paused_at === null) continue;
    rows.push({
      kind: "pausedAgent",
      key: `agent:${account.project}/${account.handle}/${account.name}`,
      project: account.project,
      handle: account.handle,
      account: account.name,
    });
  }
  return rows;
}
