import type { AccountPool, PoolAccount, PoolPolicy } from "./account-pools-queries";
import { MAX_COOLDOWN_SECONDS, MAX_FAILOVERS, MIN_COOLDOWN_SECONDS, STRATEGIES, type Strategy } from "./queries";
import { CEILING_PCT, RESERVE_PCT } from "./model";
import { poolUsage } from "./pool-model";
import { quotaOf } from "./model-access-model";

export const DEFAULT_POOL_PREFIX = "default:";
export const ACCESS_VAR = "CLAUDE_CODE_OAUTH_TOKEN";

export type PoolKind = "default" | "agent" | "shared";
export type PoolRow = { key: string; project: string; pool: AccountPool; kind: PoolKind; placeholder: boolean };
export type ProjectPools = { project: string; pools: readonly AccountPool[] | undefined };
export type PoolList = { rows: PoolRow[]; count: number; bare: string[] };

const KIND_ORDER: Record<PoolKind, number> = { default: 0, shared: 1, agent: 2 };

export const poolKind = (pool: Pick<AccountPool, "is_default" | "agent">): PoolKind => (pool.is_default ? "default" : pool.agent ? "agent" : "shared");

export function defaultPlaceholder(project: string, login: string): AccountPool {
  return {
    id: 0,
    project,
    name: `${DEFAULT_POOL_PREFIX}${login}`,
    strategy: "round-robin",
    cooldown_seconds: 3600,
    failover: true,
    max_failovers: 3,
    hard_reserve_pct: 10,
    five_hour_ceiling_pct: 90,
    is_default: true,
    owner: login,
    agent: null,
    created_by: login,
    created_at: new Date(0).toISOString(),
    accounts: [],
    agents: [],
  };
}

export function poolList(projects: readonly ProjectPools[], login: string | null): PoolList {
  const rows: PoolRow[] = [];
  const bare: string[] = [];
  let count = 0;
  for (const { project, pools } of projects) {
    if (pools === undefined) continue;
    count += pools.length;
    if (pools.length === 0) bare.push(project);
    const own = pools.some((pool) => pool.is_default && pool.owner === login);
    const listed = [...pools];
    if (login && !own) listed.push(defaultPlaceholder(project, login));
    listed
      .map((pool) => ({ key: `${project}/${pool.name}`, project, pool, kind: poolKind(pool), placeholder: pool.id === 0 }))
      .sort((a, b) => KIND_ORDER[a.kind] - KIND_ORDER[b.kind] || a.pool.name.localeCompare(b.pool.name))
      .forEach((row) => rows.push(row));
  }
  return { rows, count, bare };
}

export type PoolState = "ready" | "paused" | "cooling" | "ended";

export function poolAccountState(account: Pick<PoolAccount, "paused" | "cooldown_until" | "expires_at">, now: number): PoolState {
  if (account.expires_at && Date.parse(account.expires_at) <= now) return "ended";
  if (account.paused) return "paused";
  if (account.cooldown_until && Date.parse(account.cooldown_until) > now) return "cooling";
  return "ready";
}

export function weeklyLeft(account: Pick<PoolAccount, "last_usage">, now: number): number | null {
  const usage = poolUsage(account);
  if (!usage) return null;
  const quota = quotaOf({ last_usage: usage, last_usage_at: null }, now);
  if (quota.kind !== "windows" || !quota.weekly || quota.weekly.percent === null) return null;
  return Math.max(0, 100 - quota.weekly.percent);
}

export type PolicyForm = { strategy: Strategy; cooldownMinutes: string; failover: boolean; maxFailovers: string; reservePct: string; ceilingPct: string };
export type PolicyField = "cooldownMinutes" | "maxFailovers" | "reservePct" | "ceilingPct";

const isStrategy = (value: string): value is Strategy => (STRATEGIES as readonly string[]).includes(value);

export const policyFormOf = (pool: AccountPool): PolicyForm => ({
  strategy: isStrategy(pool.strategy) ? pool.strategy : "round-robin",
  cooldownMinutes: String(Math.round(pool.cooldown_seconds / 60)),
  failover: pool.failover,
  maxFailovers: String(pool.max_failovers),
  reservePct: String(pool.hard_reserve_pct),
  ceilingPct: String(pool.five_hour_ceiling_pct),
});

const whole = (text: string, min: number, max: number): number | null => {
  const trimmed = text.trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const value = Number(trimmed);
  return value < min || value > max ? null : value;
};

const BOUNDS: Record<PolicyField, { min: number; max: number }> = {
  cooldownMinutes: { min: MIN_COOLDOWN_SECONDS / 60, max: MAX_COOLDOWN_SECONDS / 60 },
  maxFailovers: { min: 0, max: MAX_FAILOVERS },
  reservePct: RESERVE_PCT,
  ceilingPct: CEILING_PCT,
};

const fieldsOf = (form: PolicyForm): PolicyField[] => [
  "cooldownMinutes",
  ...(form.failover ? (["maxFailovers"] as const) : []),
  ...(form.strategy === "quota-pacing" ? (["reservePct", "ceilingPct"] as const) : []),
];

export function policyProblems(form: PolicyForm): PolicyField[] {
  return fieldsOf(form).filter((field) => whole(form[field], BOUNDS[field].min, BOUNDS[field].max) === null);
}

export function policyBody(form: PolicyForm, pool: AccountPool): PoolPolicy | null {
  if (policyProblems(form).length > 0) return null;
  const value = (field: PolicyField) => whole(form[field], BOUNDS[field].min, BOUNDS[field].max) as number;
  const body: PoolPolicy = {};
  if (form.strategy !== pool.strategy) body.strategy = form.strategy;
  const cooldown = value("cooldownMinutes") * 60;
  if (cooldown !== pool.cooldown_seconds) body.cooldown_seconds = cooldown;
  if (form.failover !== pool.failover) body.failover = form.failover;
  if (form.failover && value("maxFailovers") !== pool.max_failovers) body.max_failovers = value("maxFailovers");
  if (form.strategy === "quota-pacing") {
    if (value("reservePct") !== pool.hard_reserve_pct) body.hard_reserve_pct = value("reservePct");
    if (value("ceilingPct") !== pool.five_hour_ceiling_pct) body.five_hour_ceiling_pct = value("ceilingPct");
  }
  return Object.keys(body).length > 0 ? body : null;
}
