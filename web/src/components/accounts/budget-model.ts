import { isClaudeAccount } from "./model";
import type { Account } from "./queries";

export const MAX_WEEKLY_BUDGET_USD = 1_000_000;

export const QUOTA_PROVIDERS: ReadonlySet<string> = new Set(["zai", "kimi-coding-apikey"]);

export const readsQuota = (account: Pick<Account, "gateway">) => QUOTA_PROVIDERS.has(account.gateway?.provider ?? "");

export const budgetable = (account: Pick<Account, "category" | "env_var" | "gateway">) =>
  account.category === "model" && !isClaudeAccount(account) && !readsQuota(account);

export const hasUsage = (account: Pick<Account, "last_usage" | "env_var" | "gateway" | "weekly_budget_usd">) =>
  Boolean(account.last_usage) || isClaudeAccount(account) || readsQuota(account) || typeof account.weekly_budget_usd === "number";

export type BudgetProblem = "number" | "range";

export const budgetFormOf = (account: Pick<Account, "weekly_budget_usd">) =>
  typeof account.weekly_budget_usd === "number" ? String(account.weekly_budget_usd) : "";

export function readBudget(text: string): { value: number | null; problem: BudgetProblem | null } {
  const trimmed = text.trim().replace(/^\$/, "");
  if (trimmed === "") return { value: null, problem: null };
  if (!/^\d+(\.\d{1,2})?$/.test(trimmed)) return { value: null, problem: "number" };
  const value = Number(trimmed);
  return value <= 0 || value > MAX_WEEKLY_BUDGET_USD ? { value: null, problem: "range" } : { value, problem: null };
}
