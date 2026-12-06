import type { AccountPool, PoolAccount, PoolPolicy } from "./account-pools-queries";
import { CEILING_PCT, RESERVE_PCT } from "./model";
import { type AccountUsage, STRATEGIES, type Strategy } from "./queries";

export type PoolPolicyForm = { strategy: Strategy; reservePct: string; ceilingPct: string };

const isStrategy = (value: string): value is Strategy => (STRATEGIES as readonly string[]).includes(value);

export const poolPolicyFormOf = (pool: Pick<AccountPool, "strategy" | "hard_reserve_pct" | "five_hour_ceiling_pct">): PoolPolicyForm => ({
  strategy: isStrategy(pool.strategy) ? pool.strategy : "round-robin",
  reservePct: String(pool.hard_reserve_pct),
  ceilingPct: String(pool.five_hour_ceiling_pct),
});

const percent = (text: string, bounds: { min: number; max: number }) => {
  const trimmed = text.trim();
  if (!/^\d+$/.test(trimmed)) return { value: null, problem: "whole" as const };
  const value = Number(trimmed);
  return value < bounds.min || value > bounds.max ? { value: null, problem: "range" as const } : { value, problem: null };
};

export function poolPolicyProblems(form: PoolPolicyForm): Partial<Record<"reservePct" | "ceilingPct", "whole" | "range">> {
  if (form.strategy !== "quota-pacing") return {};
  const problems: Partial<Record<"reservePct" | "ceilingPct", "whole" | "range">> = {};
  const reserve = percent(form.reservePct, RESERVE_PCT).problem;
  const ceiling = percent(form.ceilingPct, CEILING_PCT).problem;
  if (reserve) problems.reservePct = reserve;
  if (ceiling) problems.ceilingPct = ceiling;
  return problems;
}

export function poolPolicyBody(form: PoolPolicyForm, pool: Pick<AccountPool, "strategy" | "hard_reserve_pct" | "five_hour_ceiling_pct">): PoolPolicy | null {
  const body: PoolPolicy = {};
  if (form.strategy !== pool.strategy) body.strategy = form.strategy;
  if (form.strategy === "quota-pacing") {
    const reserve = percent(form.reservePct, RESERVE_PCT).value;
    const ceiling = percent(form.ceilingPct, CEILING_PCT).value;
    if (reserve !== null && reserve !== pool.hard_reserve_pct) body.hard_reserve_pct = reserve;
    if (ceiling !== null && ceiling !== pool.five_hour_ceiling_pct) body.five_hour_ceiling_pct = ceiling;
  }
  return Object.keys(body).length > 0 ? body : null;
}

const STATUSES = new Set(["allowed", "allowed_warning", "rejected"]);

export function poolUsage(account: Pick<PoolAccount, "last_usage">): AccountUsage | null {
  const usage = account.last_usage;
  if (!usage || typeof usage.status !== "string" || !STATUSES.has(usage.status)) return null;
  return usage as AccountUsage;
}
