// Budgets, the parts with no database: the levels a budget is set at, the periods, which budgets a spend counts
// against, the verdict at the limit (block, or hold and ask for an overrun), the thresholds an alert fires at, and the
// ledger's tables and CSV. Pure and browser-safe: the Budgets screen shows the same figures the server enforces.
//
// A budget is a limit in USD on one level and one subject for a period: the workspace (subject ""), a brand space
// (its id), a campaign (its id), a person (their hub login), a connector (its id, "hub" for the hub's runs) or an
// agent (a route's task, or a crew agent's handle). The connector caps and the agents' caps of the Connectors screen
// are the monthly budgets of those two levels: one figure, read and written in both places.

export const LEVELS = ["workspace", "space", "campaign", "person", "connector", "agent"] as const;
export type BudgetLevel = (typeof LEVELS)[number];

export const PERIODS = ["month", "quarter"] as const;
export type Period = (typeof PERIODS)[number];

export type AtLimit = "block" | "ask";

/** The thresholds an alert fires at, in percent of the limit, before anyone sets others. */
export const DEFAULT_THRESHOLDS: readonly number[] = [50, 80, 100];

/** Where a budget's limit is kept: the budgets table, or the cap of a connector or a route it took over. */
export type BudgetSource = "budget" | "connector" | "route";

/** The connector level's subject for what the hub's runs spend (the crew, the composer's hub sends). */
export const HUB_CONNECTOR = "hub";

export interface Budget {
  level: BudgetLevel;
  subject: string;
  period: Period;
  limitUsd: number;
  thresholds: number[];
  atLimit: AtLimit;
  source: BudgetSource;
}

export function isLevel(v: unknown): v is BudgetLevel {
  return typeof v === "string" && (LEVELS as readonly string[]).includes(v);
}
export function isPeriod(v: unknown): v is Period {
  return typeof v === "string" && (PERIODS as readonly string[]).includes(v);
}

/** The thresholds kept: whole percents from 1 to 100, each once, in order; 100 is always one of them. */
export function cleanThresholds(v: unknown): number[] | null {
  if (!Array.isArray(v) || v.length > 6) return null;
  const out = new Set<number>([100]);
  for (const x of v) {
    if (typeof x !== "number" || !Number.isInteger(x) || x < 1 || x > 100) return null;
    out.add(x);
  }
  return [...out].sort((a, b) => a - b);
}

/** The first instant (UTC) of the period `at` falls in: the month, or the calendar quarter. */
export function periodStart(period: Period, at: Date): Date {
  const y = at.getUTCFullYear();
  const m = at.getUTCMonth();
  return new Date(Date.UTC(y, period === "quarter" ? m - (m % 3) : m, 1));
}

/** The first instant of the next period. */
export function periodEnd(period: Period, at: Date): Date {
  const start = periodStart(period, at);
  return new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + (period === "quarter" ? 3 : 1), 1));
}

/** What a spend is made by and for: the budgets whose subject it matches count it. */
export interface SpendScope {
  spaceId: string;
  campaignId: string | null;
  /** The hub login of who made the call or started the crew; null for the system's own. */
  login: string | null;
  /** The connector called, or HUB_CONNECTOR for a hub run. */
  connector: string | null;
  /** The route's task of a connector call, or the crew agent's handle of a hub run. */
  agent: string | null;
}

/** The subject a scope has at a level; null when the spend has none there (a call with no campaign). */
export function subjectAt(level: BudgetLevel, s: SpendScope): string | null {
  switch (level) {
    case "workspace":
      return "";
    case "space":
      return s.spaceId;
    case "campaign":
      return s.campaignId;
    case "person":
      return s.login;
    case "connector":
      return s.connector;
    case "agent":
      return s.agent;
  }
}

export function applies(b: Pick<Budget, "level" | "subject">, s: SpendScope): boolean {
  const subject = subjectAt(b.level, s);
  return subject !== null && subject === b.subject;
}

/** A budget with what it counted in its current period and the overruns approved for that period. */
export interface BudgetState {
  budget: Budget;
  spentUsd: number;
  /** USD of approved overrun requests in this period: they raise the limit until the period ends. */
  grantedUsd: number;
}

export const limitOf = (s: BudgetState) => s.budget.limitUsd + s.grantedUsd;

/** Spent as a whole percent of the limit with its approved overruns; a limit of 0 is reached by any spend. */
export function percentOf(s: BudgetState): number {
  const limit = limitOf(s);
  if (limit <= 0) return s.spentUsd > 0 ? 100 : 0;
  return Math.floor((s.spentUsd / limit) * 100 + 1e-9);
}

/** At the limit: already reached, or this spend would pass it. */
export function overLimit(s: BudgetState, estimateUsd: number): boolean {
  const limit = limitOf(s);
  return s.spentUsd >= limit || s.spentUsd + estimateUsd > limit + 1e-9;
}

/** The order a verdict reads the budgets in: the broadest first, as the screen says ("a broader budget at 100%
 * blocks first"). */
const BREADTH: Record<BudgetLevel, number> = { workspace: 0, space: 1, campaign: 2, person: 3, connector: 4, agent: 5 };

export type BudgetVerdict =
  | { ok: true }
  | {
      ok: false;
      action: AtLimit;
      budget: Budget;
      spentUsd: number;
      limitUsd: number;
      /** USD an overrun request asks for: what passes the limit, at least 1. */
      shortUsd: number;
    };

/** May a spend of `estimateUsd` go, under the budgets that count it. A budget at its limit that blocks wins over one
 * that asks: an approval of the second would not let the spend go. Else the broadest one that asks is asked. */
export function verdict(states: readonly BudgetState[], estimateUsd: number): BudgetVerdict {
  const over = states.filter((s) => overLimit(s, estimateUsd)).sort((a, b) => BREADTH[a.budget.level] - BREADTH[b.budget.level]);
  const hit = over.find((s) => s.budget.atLimit === "block") ?? over[0];
  if (!hit) return { ok: true };
  const limitUsd = limitOf(hit);
  const shortUsd = Math.max(1, Math.ceil(hit.spentUsd + estimateUsd - limitUsd));
  return { ok: false, action: hit.budget.atLimit, budget: hit.budget, spentUsd: hit.spentUsd, limitUsd, shortUsd };
}

/** The refusal a governed call records: the caps it took over keep their reasons, every other level is "budget". */
export function refusalOf(level: BudgetLevel): "connector_cap" | "agent_cap" | "budget" {
  return level === "connector" ? "connector_cap" : level === "agent" ? "agent_cap" : "budget";
}

const usd = (n: number) => `${n.toFixed(2)} USD`;

export function verdictMessage(v: Exclude<BudgetVerdict, { ok: true }>, name: string, requested: boolean): string {
  const where = `the ${v.budget.level === "space" ? "brand space" : v.budget.level} budget ${name}`;
  const head = `${where} spent ${usd(v.spentUsd)} of ${usd(v.limitUsd)} this ${v.budget.period}`;
  if (v.action === "block") return `${head}: new spending is blocked at the limit`;
  return requested ? `${head}: the spend waits for an overrun approval (${usd(v.shortUsd)} asked)` : `${head}: an overrun request waits for an answer`;
}

/** The thresholds a budget has reached: an alert fires once for each, in its period. */
export function reached(s: BudgetState): number[] {
  const pct = percentOf(s);
  return s.budget.thresholds.filter((t) => pct >= t);
}

// The ledger: one row per connector call and per hub run.

export type LedgerKind = "call" | "run";

export interface LedgerRow {
  id: string;
  at: string;
  kind: LedgerKind;
  /** The connector of a call, or HUB_CONNECTOR for a run. */
  connector: string;
  /** The route's task of a call, the crew agent's handle of a run; null when none. */
  agent: string | null;
  /** What it was: the connector's model, or the run's title. */
  what: string;
  detail: string;
  campaignId: string | null;
  campaign: string | null;
  login: string | null;
  person: string | null;
  costUsd: number;
}

export const GROUPS = ["connector", "agent", "campaign", "person"] as const;
export type LedgerGroup = (typeof GROUPS)[number];

export interface LedgerTotal {
  key: string;
  label: string;
  calls: number;
  runs: number;
  costUsd: number;
}

const round6 = (n: number) => Math.round(n * 1e6) / 1e6;

/** The ledger's rows summed by connector, agent, campaign or person, the most spent first. */
export function groupLedger(rows: readonly LedgerRow[], by: LedgerGroup): LedgerTotal[] {
  return mergeTotals(
    rows.map((r) => {
      const [key, label] =
        by === "connector"
          ? [r.connector, r.connector]
          : by === "agent"
            ? [r.agent ?? "", r.agent ?? "-"]
            : by === "campaign"
              ? [r.campaignId ?? "", r.campaign ?? "-"]
              : [r.login ?? "", r.person ?? r.login ?? "-"];
      return { key, label, calls: r.kind === "call" ? 1 : 0, runs: r.kind === "run" ? 1 : 0, costUsd: r.costUsd };
    }),
  );
}

/** Partial totals (one per row, or one per key of calls and of runs) added up by key, the most spent first. */
export function mergeTotals(parts: Iterable<LedgerTotal>): LedgerTotal[] {
  const out = new Map<string, LedgerTotal>();
  for (const p of parts) {
    const cur = out.get(p.key) ?? { key: p.key, label: p.label, calls: 0, runs: 0, costUsd: 0 };
    cur.calls += p.calls;
    cur.runs += p.runs;
    cur.costUsd = round6(cur.costUsd + p.costUsd);
    out.set(p.key, cur);
  }
  return [...out.values()].sort((a, b) => b.costUsd - a.costUsd || a.label.localeCompare(b.label));
}

function csvCell(v: string): string {
  // A cell a spreadsheet would read as a formula starts with a quote instead.
  const safe = /^[=+\-@\t\r]/.test(v) ? `'${v}` : v;
  return /[",\r\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

export const csv = (head: string[], lines: string[][]) => [head.join(","), ...lines.map((l) => l.map(csvCell).join(","))].join("\r\n") + "\r\n";

/** The rows as CSV, exactly the rows given. */
export function ledgerCsv(rows: readonly LedgerRow[]): string {
  return csv(
    ["time", "kind", "connector", "agent", "what", "detail", "campaign", "person", "cost_usd"],
    rows.map((r) => [r.at, r.kind, r.connector, r.agent ?? "", r.what, r.detail, r.campaign ?? "", r.person ?? r.login ?? "", r.costUsd.toFixed(6)]),
  );
}

/** One table of the ledger summed by `by`, as CSV. */
export function totalsCsv(totals: readonly LedgerTotal[], by: LedgerGroup): string {
  return csv([by, "calls", "runs", "cost_usd"], totals.map((t) => [t.label, String(t.calls), String(t.runs), t.costUsd.toFixed(6)]));
}
