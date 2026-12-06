import {
  type Account,
  CLAUDE_TOKEN_VAR,
  type AccountPolicy,
  type AccountPolicyWrite,
  DEFAULT_POLICY,
  MAX_COOLDOWN_SECONDS,
  MAX_FAILOVERS,
  MAX_PRIORITY,
  MAX_WEIGHT,
  MIN_COOLDOWN_SECONDS,
  type Strategy,
} from "./queries";

export type PolicyRow = AccountPolicyWrite & { project: string; custom: boolean; updated_at: string | null };

export function policyRows(accounts: Account[], policies: AccountPolicy[]): PolicyRow[] {
  const set = new Map(policies.map((policy) => [policy.project, policy]));
  const projects = new Set([...accounts.flatMap((account) => account.projects), ...set.keys()]);
  return [...projects].sort().map((project) => {
    const policy = set.get(project);
    return policy
      ? { ...policy, custom: true }
      : { ...DEFAULT_POLICY, project, custom: false, updated_at: null };
  });
}

export type AccountForm = { weight: string; priority: string };
export type PolicyForm = {
  strategy: Strategy;
  cooldownMinutes: string;
  failover: boolean;
  maxFailovers: string;
  reservePct: string;
  ceilingPct: string;
};
export type Problem = "range" | "whole";

function whole(text: string, min: number, max: number): { value: number | null; problem: Problem | null } {
  if (!/^\d+$/.test(text.trim())) return { value: null, problem: "whole" };
  const value = Number(text.trim());
  return value < min || value > max ? { value: null, problem: "range" } : { value, problem: null };
}

export const accountFormOf = (account: Account): AccountForm => ({ weight: String(account.weight), priority: String(account.priority) });

export function accountProblems(form: AccountForm): Partial<Record<keyof AccountForm, Problem>> {
  const problems: Partial<Record<keyof AccountForm, Problem>> = {};
  const weight = whole(form.weight, 0, MAX_WEIGHT).problem;
  const priority = whole(form.priority, 0, MAX_PRIORITY).problem;
  if (weight) problems.weight = weight;
  if (priority) problems.priority = priority;
  return problems;
}

export const accountBody = (form: AccountForm) => ({ weight: Number(form.weight.trim()), priority: Number(form.priority.trim()) });

export const policyFormOf = (policy: AccountPolicyWrite): PolicyForm => ({
  strategy: policy.strategy,
  cooldownMinutes: String(Math.round(policy.cooldown_seconds / 60)),
  failover: policy.failover,
  maxFailovers: String(policy.max_failovers),
  reservePct: String(policy.hard_reserve_pct),
  ceilingPct: String(policy.five_hour_ceiling_pct),
});

export const RESERVE_PCT = { min: 0, max: 100 };
export const CEILING_PCT = { min: 1, max: 100 };

type PolicyField = "cooldownMinutes" | "maxFailovers" | "reservePct" | "ceilingPct";

export const COOLDOWN_MINUTES = { min: MIN_COOLDOWN_SECONDS / 60, max: MAX_COOLDOWN_SECONDS / 60 };

export function policyProblems(form: PolicyForm): Partial<Record<PolicyField, Problem>> {
  const problems: Partial<Record<PolicyField, Problem>> = {};
  const cooldown = whole(form.cooldownMinutes, COOLDOWN_MINUTES.min, COOLDOWN_MINUTES.max).problem;
  // With failover off the field is hidden, and what it held is sent only when it is a valid number.
  const failovers = form.failover ? whole(form.maxFailovers, 0, MAX_FAILOVERS).problem : null;
  if (cooldown) problems.cooldownMinutes = cooldown;
  if (failovers) problems.maxFailovers = failovers;
  // The thresholds are fields of quota-pacing alone; under another strategy what they held is kept when valid.
  if (form.strategy === "quota-pacing") {
    const reserve = whole(form.reservePct, RESERVE_PCT.min, RESERVE_PCT.max).problem;
    const ceiling = whole(form.ceilingPct, CEILING_PCT.min, CEILING_PCT.max).problem;
    if (reserve) problems.reservePct = reserve;
    if (ceiling) problems.ceilingPct = ceiling;
  }
  return problems;
}

export function policyBody(form: PolicyForm): AccountPolicyWrite {
  return {
    strategy: form.strategy,
    cooldown_seconds: Number(form.cooldownMinutes.trim()) * 60,
    failover: form.failover,
    max_failovers: whole(form.maxFailovers, 0, MAX_FAILOVERS).value ?? DEFAULT_POLICY.max_failovers,
    hard_reserve_pct: whole(form.reservePct, RESERVE_PCT.min, RESERVE_PCT.max).value ?? DEFAULT_POLICY.hard_reserve_pct,
    five_hour_ceiling_pct: whole(form.ceilingPct, CEILING_PCT.min, CEILING_PCT.max).value ?? DEFAULT_POLICY.five_hour_ceiling_pct,
  };
}

const DAY_MS = 24 * 60 * 60 * 1000;
export const RENEW_WITHIN_DAYS = 30;

export function renewalDue(account: Pick<Account, "expires_at"> & Partial<Pick<Account, "auth">>, now: number): { at: string; days: number } | null {
  if (!account.expires_at || account.auth === "oauth") return null;
  const left = Date.parse(account.expires_at) - now;
  if (!Number.isFinite(left) || left <= 0 || left > RENEW_WITHIN_DAYS * DAY_MS) return null;
  return { at: account.expires_at, days: Math.ceil(left / DAY_MS) };
}

export const isClaudeAccount = (account: Pick<Account, "env_var">) => account.env_var === CLAUDE_TOKEN_VAR;

export const resumable = (account: { paused_at: string | null; state: string }) => account.paused_at !== null || account.state === "cooling";

export const ACCOUNT_GROUPS = [
  { id: "model", category: "model" },
  { id: "service", category: "service" },
] as const satisfies readonly { id: string; category: Account["category"] }[];
export type AccountGroupId = (typeof ACCOUNT_GROUPS)[number]["id"];

export function groupAccounts(accounts: Account[]): { id: AccountGroupId; accounts: Account[] }[] {
  return ACCOUNT_GROUPS.map(({ id, category }) => ({ id, accounts: accounts.filter((account) => account.category === category) }));
}

export function sharedVariables(accounts: Account[]): Set<string> {
  const seen = new Map<string, number>();
  for (const account of accounts) seen.set(account.env_var, (seen.get(account.env_var) ?? 0) + 1);
  return new Set([...seen].filter(([, count]) => count >= 2).map(([variable]) => variable));
}

export type ServiceEntry = { key: string; provider: Account["provider"]; projects: string[]; accounts: Account[] };

export function serviceEntries(accounts: Account[]): ServiceEntry[] {
  const entries = new Map<string, ServiceEntry>();
  for (const account of accounts) {
    const projects = [...account.projects].sort();
    const key = `${account.provider}:${projects.join(",")}`;
    const entry = entries.get(key);
    if (entry) entry.accounts.push(account);
    else entries.set(key, { key, provider: account.provider, projects, accounts: [account] });
  }
  return [...entries.values()];
}

export function entryAccount(entry: ServiceEntry): Account {
  return entry.accounts.find((account) => account.state !== "ready") ?? entry.accounts[0];
}

export function lastLeased(accounts: Account[]): string | null {
  return accounts.reduce<string | null>((latest, { last_leased_at: at }) => (at && (!latest || Date.parse(at) > Date.parse(latest)) ? at : latest), null);
}
