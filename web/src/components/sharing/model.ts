import type { components } from "@/lib/api/schema";

type Schemas = components["schemas"];
export type CredentialShare = Schemas["CredentialShare"];
export type ShareWrite = Schemas["ShareWrite"];
export type GranteeKind = CredentialShare["grantee_kind"];
export type Level = NonNullable<CredentialShare["level"]>;

export const TERMS_WARNING =
  "This is a personal Claude subscription token. Anthropic's Consumer Terms (section 2) do not allow you to let " +
  "anyone else use your account. Anthropic may limit, suspend or close the account without notice. Every request " +
  "a run makes with this token is made in your name, as the account holder.";

export const GRANTEE_KINDS = ["user", "unit", "all"] as const satisfies readonly GranteeKind[];
export const LEVELS = ["A0", "A1", "A2", "A3", "A4", "A5"] as const satisfies readonly Level[];
export const MAX_BUDGET_USD = 1_000_000;
export const MAX_RUNNING = 100;
export const LOGIN_NAME = /^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$/;
export const UNIT_SLUG = /^[a-z0-9][a-z0-9-]{0,62}$/;
export const ENDS_SOON_DAYS = 7;
export const SUBSCRIPTION_VAR = "CLAUDE_CODE_OAUTH_TOKEN";

const DAY_MS = 86_400_000;

export type ShareTarget = { name: string; projects: string[]; subscription: boolean };

export const isSubscription = (kind: string, envVar: string | null | undefined) => kind === "env" && envVar === SUBSCRIPTION_VAR;

export type ShareForm = {
  secret: string;
  granteeKind: GranteeKind;
  login: string;
  unit: string;
  projects: string[];
  level: Level | "";
  budget: string;
  ceiling: string;
  maxRunning: string;
  expires: string;
  termsAck: boolean;
};

export type ShareField = "login" | "unit" | "projects" | "budget" | "ceiling" | "maxRunning" | "expires" | "termsAck";
export type ShareProblem = "required" | "pattern" | "range" | "whole" | "past" | "ack";

export function emptyShareForm(target: ShareTarget | null): ShareForm {
  return {
    secret: target?.name ?? "",
    granteeKind: "user",
    login: "",
    unit: "",
    projects: target ? [...target.projects].sort() : [],
    level: "",
    budget: "",
    ceiling: "",
    maxRunning: "",
    expires: "",
    termsAck: false,
  };
}

export const utcDay = (now: number) => new Date(now).toISOString().slice(0, 10);

function wholeIn(value: string, min: number, max: number): ShareProblem | null {
  const text = value.trim();
  if (text === "") return null;
  if (!/^\d+$/.test(text)) return "whole";
  const number = Number(text);
  return number < min || number > max ? "range" : null;
}

export function shareProblems(form: ShareForm, target: ShareTarget | null, now: number): Partial<Record<ShareField, ShareProblem>> {
  const problems: Partial<Record<ShareField, ShareProblem>> = {};
  if (form.granteeKind === "user") {
    const login = form.login.trim();
    if (!login) problems.login = "required";
    else if (!LOGIN_NAME.test(login)) problems.login = "pattern";
  }
  if (form.granteeKind === "unit") {
    const unit = form.unit.trim();
    if (!unit) problems.unit = "required";
    else if (!UNIT_SLUG.test(unit)) problems.unit = "pattern";
  }
  if (form.projects.length === 0) problems.projects = "required";
  const budget = form.budget.trim();
  if (budget !== "") {
    const number = Number(budget);
    if (!/^\d+(\.\d{1,2})?$/.test(budget)) problems.budget = "pattern";
    else if (number <= 0 || number > MAX_BUDGET_USD) problems.budget = "range";
  }
  const ceiling = wholeIn(form.ceiling, 1, 100);
  if (ceiling) problems.ceiling = ceiling;
  const running = wholeIn(form.maxRunning, 1, MAX_RUNNING);
  if (running) problems.maxRunning = running;
  if (form.expires && form.expires <= utcDay(now)) problems.expires = "past";
  if (target?.subscription && !form.termsAck) problems.termsAck = "ack";
  return problems;
}

export function shareBody(form: ShareForm, target: ShareTarget | null): ShareWrite {
  const number = (value: string) => (value.trim() === "" ? undefined : Number(value.trim()));
  return {
    grantee_kind: form.granteeKind,
    ...(form.granteeKind === "user" ? { login: form.login.trim() } : {}),
    ...(form.granteeKind === "unit" ? { unit: form.unit.trim() } : {}),
    projects: form.projects,
    ...(form.level ? { level: form.level } : {}),
    ...(number(form.budget) === undefined ? {} : { budget_usd: number(form.budget) }),
    ...(number(form.ceiling) === undefined ? {} : { usage_ceiling_pct: number(form.ceiling) }),
    ...(number(form.maxRunning) === undefined ? {} : { max_running: number(form.maxRunning) }),
    ...(form.expires ? { expires_at: `${form.expires}T00:00:00Z` } : {}),
    terms_ack: Boolean(target?.subscription && form.termsAck),
  };
}

export function endsSoon(share: Pick<CredentialShare, "expires_at">, now: number): boolean {
  if (!share.expires_at) return false;
  const left = new Date(share.expires_at).getTime() - now;
  return left > 0 && left <= ENDS_SOON_DAYS * DAY_MS;
}

export function liveShares(items: { shares: CredentialShare[] }[]): CredentialShare[] {
  return items.flatMap((item) => item.shares).filter((share) => share.revoked_at === null).sort((a, b) => b.id - a.id);
}

export type ShareStatus = "active" | "endsSoon" | "ended";
export const EXTEND_DAYS = 30;

export function shareStatus(share: Pick<CredentialShare, "expires_at">, now: number): ShareStatus {
  if (share.expires_at && Date.parse(share.expires_at) <= now) return "ended";
  return endsSoon(share, now) ? "endsSoon" : "active";
}

export function extendedEnd(share: Pick<CredentialShare, "expires_at">, now: number): string {
  const from = Math.max(now, share.expires_at ? Date.parse(share.expires_at) : now);
  return `${utcDay(from + EXTEND_DAYS * DAY_MS)}T00:00:00Z`;
}

export type MemberSpend = { principal: string | null; cost_month_usd: number };

export function shareSpent(share: Pick<CredentialShare, "grantee_kind" | "grantee">, costs: readonly MemberSpend[], owner: string | null): number {
  const counted = share.grantee_kind === "user" ? costs.filter((row) => row.principal === share.grantee) : costs.filter((row) => row.principal !== owner);
  return counted.reduce((sum, row) => sum + row.cost_month_usd, 0);
}

export type BudgetUse = { spent: number; budget: number; percent: number };

export function budgetUse(share: Pick<CredentialShare, "budget_usd">, spent: number): BudgetUse | null {
  if (share.budget_usd === null || share.budget_usd <= 0) return null;
  return { spent, budget: share.budget_usd, percent: Math.round((spent / share.budget_usd) * 100) };
}
