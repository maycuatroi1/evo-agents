import { usageWindows, type UsageWindowView } from "@/components/data/usage-model";

import { STALE_USAGE_DAYS } from "./overview-model";
import type { ProviderAccount } from "./provider-queries";
import type { Account } from "./queries";

const DAY_MS = 24 * 3600 * 1000;
export const SESSION_WINDOW = "five_hour";
export const WEEKLY_WINDOW = "seven_day";

export type ModelAccessTables = { claude: Account[]; keys: Account[] };

export function modelAccessTables(accounts: readonly Account[]): ModelAccessTables {
  const models = accounts.filter((account) => account.category === "model");
  return {
    claude: models.filter((account) => account.provider === "claude"),
    keys: models.filter((account) => account.provider !== "claude"),
  };
}

export type Quota =
  | { kind: "none" }
  | { kind: "stale"; since: string }
  | { kind: "windows"; session: UsageWindowView | null; weekly: UsageWindowView | null };

export function quotaOf(account: Pick<Account, "last_usage" | "last_usage_at">, now: number): Quota {
  if (!account.last_usage) return { kind: "none" };
  if (account.last_usage_at && Date.parse(account.last_usage_at) < now - STALE_USAGE_DAYS * DAY_MS) {
    return { kind: "stale", since: account.last_usage_at };
  }
  const windows = usageWindows(account.last_usage, now);
  const find = (name: string) => windows.find((window) => window.name === name && window.percent !== null) ?? null;
  return { kind: "windows", session: find(SESSION_WINDOW), weekly: find(WEEKLY_WINDOW) };
}

export type Use =
  | { kind: "inUse"; runs: Account["held_by"] }
  | { kind: "cooling"; until: string | null; reason: string | null }
  | { kind: "ready" }
  | { kind: "other"; state: Exclude<Account["state"], "ready" | "cooling"> };

export function accountUse(account: Pick<Account, "state" | "held_by" | "cooldown_until" | "cooldown_reason">): Use {
  if (account.state === "cooling") return { kind: "cooling", until: account.cooldown_until, reason: account.cooldown_reason };
  if (account.state !== "ready") return { kind: "other", state: account.state };
  return account.held_by.length > 0 ? { kind: "inUse", runs: account.held_by } : { kind: "ready" };
}

export function keyModels(key: Pick<ProviderAccount, "models" | "alias">, prefix: string | null, query: string): string[] {
  const named = key.models.map((model) => `${prefix ?? key.alias}/${model}`);
  const needle = query.trim().toLowerCase();
  return needle ? named.filter((model) => model.toLowerCase().includes(needle)) : named;
}
