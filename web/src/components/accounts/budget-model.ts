import { isClaudeAccount } from "./model";
import type { Account } from "./queries";

/**
 * Weekly budgets and provider quotas of model accounts (docs/credentials.md, section "Accounts"). An account without a
 * usage window of its own (an API key) may have a weekly budget in dollars, which the hub turns into its `seven_day`
 * window: the cost of its runs this week over the budget. A Z.ai Coding Plan or Kimi Code account reads its windows
 * from its provider.
 */

/** `accounts.MAX_WEEKLY_BUDGET_USD` of the API. */
export const MAX_WEEKLY_BUDGET_USD = 1_000_000;

/** The catalog ids of the providers whose accounts the hub reads the quota of (`evo_agents.hub.quota.QUOTA_APIS`). */
export const QUOTA_PROVIDERS: ReadonlySet<string> = new Set(["zai", "kimi-coding-apikey"]);

/** Whether the account is a provider account whose quota the hub reads, and can read again on demand. */
export const readsQuota = (account: Pick<Account, "gateway">) => QUOTA_PROVIDERS.has(account.gateway?.provider ?? "");

/**
 * Whether a weekly budget means something for the account: a model account whose windows its runtime does not give,
 * so neither a Claude sign-in nor an account whose provider reports its quota.
 */
export const budgetable = (account: Pick<Account, "category" | "env_var" | "gateway">) =>
  account.category === "model" && !isClaudeAccount(account) && !readsQuota(account);

/** Whether the account shows usage bars: a report holds some, or it is an account whose windows the hub reads. */
export const hasUsage = (account: Pick<Account, "last_usage" | "env_var" | "gateway" | "weekly_budget_usd">) =>
  Boolean(account.last_usage) || isClaudeAccount(account) || readsQuota(account) || typeof account.weekly_budget_usd === "number";

export type BudgetProblem = "number" | "range";

/** The budget field of an account: its dollars, or empty for none. */
export const budgetFormOf = (account: Pick<Account, "weekly_budget_usd">) =>
  typeof account.weekly_budget_usd === "number" ? String(account.weekly_budget_usd) : "";

/** What a budget field holds: dollars above 0 up to the maximum, with cents at most; empty drops the budget. */
export function readBudget(text: string): { value: number | null; problem: BudgetProblem | null } {
  const trimmed = text.trim().replace(/^\$/, "");
  if (trimmed === "") return { value: null, problem: null };
  if (!/^\d+(\.\d{1,2})?$/.test(trimmed)) return { value: null, problem: "number" };
  const value = Number(trimmed);
  return value <= 0 || value > MAX_WEEKLY_BUDGET_USD ? { value: null, problem: "range" } : { value, problem: null };
}
