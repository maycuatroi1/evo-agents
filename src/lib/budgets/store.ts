import type { AGUIEvent } from "@ag-ui/core";
import { EventType } from "@ag-ui/core";
import { and, desc, eq, gte, inArray, lt, sql, type SQL } from "drizzle-orm";
import type { Db } from "@/db/client";
import {
  budgetAlerts,
  budgetOverruns,
  budgets,
  campaigns,
  connectorCalls,
  connectorRoutes,
  connectorSettings,
  hubRunSpend,
  members,
  spaces,
} from "@/db/schema";
import { audit } from "../access/store";
import { freshTranslator, isFinal } from "../agui/translate";
import { spentOf } from "../crew/runtime";
import type { HubCall } from "../dlp";
import type { Actor } from "../access/store";
import { connectorById, defaultRoute, ROUTE_SLOTS, slotById } from "../connectors/registry";
import { routeOf } from "../connectors/store";
import {
  applies,
  DEFAULT_THRESHOLDS,
  HUB_CONNECTOR,
  mergeTotals,
  percentOf,
  periodEnd,
  periodStart,
  reached,
  refusalOf,
  verdict,
  verdictMessage,
  type AtLimit,
  type Budget,
  type BudgetLevel,
  type BudgetState,
  type LedgerGroup,
  type LedgerKind,
  type LedgerRow,
  type LedgerTotal,
  type Period,
  type SpendScope,
} from "./model";

// The budgets on Postgres: their limits (the budgets table, and the caps of connectors and routes they took over),
// what each counted in its period (connector_calls and hub_run_spend), the overrun requests, the alerts, and the gate
// every spend asks first: a governed call (Flow, the composer of Execute, a test call), a crew run and a hub send.

const SPENDING = ["ok", "pending"];

export class BudgetError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

type BudgetRow = typeof budgets.$inferSelect;

const fromRow = (r: BudgetRow, source: Budget["source"] = "budget"): Budget => ({
  level: r.level,
  subject: r.subject,
  period: r.period,
  limitUsd: r.limitUsd,
  thresholds: r.thresholds?.length ? r.thresholds : [...DEFAULT_THRESHOLDS],
  atLimit: r.atLimit,
  source,
});

/** Every budget: the budgets table, and the monthly caps of connectors and routes as the monthly budgets of the
 * connector and agent levels, with the thresholds and rule a row of the table keeps for them (block by default). A
 * cap cleared on the Connectors screen leaves no budget, whatever the table keeps. */
export async function listBudgets(db: Db): Promise<Budget[]> {
  const [rows, caps, routes] = await Promise.all([
    db.select().from(budgets),
    db.select({ connector: connectorSettings.connector, cap: connectorSettings.monthlyCapUsd }).from(connectorSettings),
    db.select().from(connectorRoutes),
  ]);
  const key = (level: string, subject: string, period: string) => `${level}\u0000${subject}\u0000${period}`;
  const kept = new Map(rows.map((r) => [key(r.level, r.subject, r.period), r]));
  const out: Budget[] = rows.filter((r) => !(r.period === "month" && (r.level === "connector" || r.level === "agent"))).map((r) => fromRow(r));
  const taken = (level: BudgetLevel, subject: string, cap: number | null, source: "connector" | "route") => {
    if (cap === null) return;
    const r = kept.get(key(level, subject, "month"));
    out.push({ level, subject, period: "month", limitUsd: cap, thresholds: r?.thresholds?.length ? r.thresholds : [...DEFAULT_THRESHOLDS], atLimit: r?.atLimit ?? "block", source });
  };
  for (const c of caps) taken("connector", c.connector, c.cap, "connector");
  // The hub's runs have no connector row: their monthly budget is a row of the table like any other.
  const hub = kept.get(key("connector", HUB_CONNECTOR, "month"));
  if (hub) out.push(fromRow(hub));
  for (const s of ROUTE_SLOTS) taken("agent", s.id, routeOf(routes.find((r) => r.slot === s.id), s.id).monthlyCapUsd, "route");
  // An agent budget on a crew agent's handle (not a route's task) is a row of the table too.
  for (const r of rows) if (r.level === "agent" && r.period === "month" && !slotById(r.subject)) out.push(fromRow(r));
  return out;
}

/** The connector calls and hub runs a budget counts, as SQL filters on each table. */
function filters(b: Pick<Budget, "level" | "subject">): { calls: SQL | undefined; runs: SQL | undefined | false } {
  switch (b.level) {
    case "workspace":
      return { calls: undefined, runs: undefined };
    case "space":
      return { calls: eq(connectorCalls.spaceId, b.subject), runs: eq(hubRunSpend.spaceId, b.subject) };
    case "campaign":
      return { calls: eq(connectorCalls.campaignId, b.subject), runs: eq(hubRunSpend.campaignId, b.subject) };
    case "person":
      return { calls: eq(connectorCalls.createdBy, b.subject), runs: eq(hubRunSpend.login, b.subject) };
    case "connector":
      return b.subject === HUB_CONNECTOR ? { calls: sql`false`, runs: undefined } : { calls: eq(connectorCalls.connector, b.subject), runs: false };
    case "agent":
      return { calls: eq(connectorCalls.slot, b.subject), runs: eq(hubRunSpend.agent, b.subject) };
  }
}

/** USD a budget counted in the period `now` falls in. */
export async function spentIn(db: Db, b: Pick<Budget, "level" | "subject" | "period">, now: Date): Promise<number> {
  const from = periodStart(b.period, now);
  const to = periodEnd(b.period, now);
  const f = filters(b);
  const [calls] = await db
    .select({ usd: sql<number>`coalesce(sum(${connectorCalls.costUsd}), 0)::float8` })
    .from(connectorCalls)
    .where(and(inArray(connectorCalls.status, SPENDING), gte(connectorCalls.createdAt, from), lt(connectorCalls.createdAt, to), f.calls));
  let runs = 0;
  if (f.runs !== false) {
    const [r] = await db
      .select({ usd: sql<number>`coalesce(sum(${hubRunSpend.costUsd}), 0)::float8` })
      .from(hubRunSpend)
      .where(and(gte(hubRunSpend.createdAt, from), lt(hubRunSpend.createdAt, to), f.runs));
    runs = Number(r?.usd ?? 0);
  }
  return Math.round((Number(calls?.usd ?? 0) + runs) * 1e6) / 1e6;
}

const sameBudget = (b: Pick<Budget, "level" | "subject" | "period">, start: Date) => [
  eq(budgetOverruns.level, b.level),
  eq(budgetOverruns.subject, b.subject),
  eq(budgetOverruns.period, b.period),
  eq(budgetOverruns.periodStart, start),
];

export async function grantedIn(db: Db, b: Pick<Budget, "level" | "subject" | "period">, now: Date): Promise<number> {
  const [row] = await db
    .select({ usd: sql<number>`coalesce(sum(${budgetOverruns.amountUsd}), 0)::float8` })
    .from(budgetOverruns)
    .where(and(...sameBudget(b, periodStart(b.period, now)), eq(budgetOverruns.status, "approved")));
  return Number(row?.usd ?? 0);
}

export async function statesOf(db: Db, list: readonly Budget[], now: Date): Promise<BudgetState[]> {
  return Promise.all(list.map(async (budget) => ({ budget, spentUsd: await spentIn(db, budget, now), grantedUsd: await grantedIn(db, budget, now) })));
}

/** What a gate answers a spend: go, or the refusal a caller records and shows. */
export type GateAnswer =
  | { ok: true }
  | { ok: false; action: AtLimit; reason: "connector_cap" | "agent_cap" | "budget"; message: string; requestId: string | null; budget: Budget };

export interface BudgetGate {
  /** May a spend of `estimateUsd` go now. A budget that asks at its limit files an overrun request (one open per
   * budget and period) and holds the spend until someone answers it. */
  check(scope: SpendScope, estimateUsd: number): Promise<GateAnswer>;
  /** After a spend was counted: the thresholds it made a budget reach, each alerted once per period, into the
   * campaign's thread and the Budgets screen. */
  spent(scope: SpendScope): Promise<void>;
}

/** The name a budget's subject goes by on the screen and in a message. */
export async function nameOf(db: Db, level: BudgetLevel, subject: string): Promise<string> {
  switch (level) {
    case "workspace":
      return "workspace";
    case "space": {
      const [r] = await db.select({ n: spaces.name }).from(spaces).where(eq(spaces.id, subject));
      return r?.n ?? subject;
    }
    case "campaign": {
      const [r] = await db.select({ n: campaigns.title }).from(campaigns).where(eq(campaigns.id, subject));
      return r?.n ?? subject;
    }
    case "person": {
      const [r] = await db.select({ n: members.displayName }).from(members).where(eq(members.hubLogin, subject));
      return r?.n ?? subject;
    }
    case "connector":
      return subject === HUB_CONNECTOR ? "hub runs" : (connectorById(subject)?.name ?? subject);
    case "agent":
      return subject;
  }
}

export function alertEvent(a: { level: BudgetLevel; subject: string; name: string; period: Period; threshold: number; spentUsd: number; limitUsd: number }, now: number): AGUIEvent {
  return { type: EventType.CUSTOM, name: "evo.budget_alert", value: a, timestamp: now } as AGUIEvent;
}

export function pgBudgetGate(db: Db, emit: (campaignId: string, events: AGUIEvent[]) => Promise<void>, now: () => Date = () => new Date()): BudgetGate {
  const applying = async (scope: SpendScope) => (await listBudgets(db)).filter((b) => applies(b, scope));
  return {
    async check(scope, estimateUsd) {
      const at = now();
      const v = verdict(await statesOf(db, await applying(scope), at), estimateUsd);
      if (v.ok) return v;
      const name = await nameOf(db, v.budget.level, v.budget.subject);
      let requestId: string | null = null;
      let filed = false;
      if (v.action === "ask") {
        const start = periodStart(v.budget.period, at);
        const made = await db
          .insert(budgetOverruns)
          .values({
            level: v.budget.level,
            subject: v.budget.subject,
            period: v.budget.period,
            periodStart: start,
            amountUsd: v.shortUsd,
            reason: `held at the limit: ${scope.connector ?? "spend"}${scope.agent ? ` for ${scope.agent}` : ""}`,
            campaignId: scope.campaignId,
            requestedBy: scope.login ?? "system",
          })
          .onConflictDoNothing()
          .returning({ id: budgetOverruns.id });
        filed = made.length > 0;
        requestId = made[0]?.id ?? null;
        if (!requestId) {
          const [open] = await db.select({ id: budgetOverruns.id }).from(budgetOverruns).where(and(...sameBudget(v.budget, start), eq(budgetOverruns.status, "open")));
          requestId = open?.id ?? null;
        }
      }
      return { ok: false, action: v.action, reason: refusalOf(v.budget.level), message: verdictMessage(v, name, filed), requestId, budget: v.budget };
    },
    async spent(scope) {
      const at = now();
      for (const s of await statesOf(db, await applying(scope), at)) {
        const hit = reached(s);
        if (!hit.length) continue;
        const made = await db
          .insert(budgetAlerts)
          .values(
            hit.map((threshold) => ({
              level: s.budget.level,
              subject: s.budget.subject,
              period: s.budget.period,
              periodStart: periodStart(s.budget.period, at),
              threshold,
              spentUsd: s.spentUsd,
              limitUsd: s.budget.limitUsd + s.grantedUsd,
              campaignId: scope.campaignId,
            })),
          )
          .onConflictDoNothing()
          .returning({ threshold: budgetAlerts.threshold });
        if (!made.length || !scope.campaignId) continue;
        const name = await nameOf(db, s.budget.level, s.budget.subject);
        const top = Math.max(...made.map((m) => m.threshold));
        await emit(scope.campaignId, [
          alertEvent({ level: s.budget.level, subject: s.budget.subject, name, period: s.budget.period, threshold: top, spentUsd: s.spentUsd, limitUsd: s.budget.limitUsd + s.grantedUsd }, at.getTime()),
        ]);
      }
    },
  };
}

// The hub runs of the crew.

export interface HubRunEntry {
  project: string;
  runId: number;
  spaceId: string;
  campaignId: string | null;
  agent: string;
  title: string;
  login: string | null;
  costUsd: number;
}

/** A hub run's latest figure: made on its first, then only its cost and time move. */
export async function recordHubRun(db: Db, e: HubRunEntry & { settled?: boolean }): Promise<void> {
  await db
    .insert(hubRunSpend)
    .values(e)
    .onConflictDoUpdate({ target: [hubRunSpend.project, hubRunSpend.runId], set: { costUsd: e.costUsd, updatedAt: sql`now()` } });
}

// The hub task runs the composer sends.

/** The agent a composer's hub task run is booked to: it runs under the person's own principal, not a crew agent. */
export const COMPOSER_AGENT = "composer";

/** Book a task run the composer just sent, at no cost yet: settleHubRuns reads what it spent until it ends. */
export async function recordSentRun(db: Db, e: Omit<HubRunEntry, "agent" | "costUsd">): Promise<void> {
  await recordHubRun(db, { ...e, agent: COMPOSER_AGENT, costUsd: 0, settled: false });
}

/** The open composer runs (of a campaign, or all) read again from the hub (GET .../runs/{id}, as the caller): each
 * keeps the latest figure of what it spent, and one that ended is settled. A run the caller cannot read stays open
 * for the next reader; the hub's errors never fail the caller's request. */
export async function settleHubRuns(db: Db, hub: HubCall, campaignId?: string): Promise<void> {
  const open = await db
    .select({ project: hubRunSpend.project, runId: hubRunSpend.runId, costUsd: hubRunSpend.costUsd })
    .from(hubRunSpend)
    .where(and(eq(hubRunSpend.settled, false), campaignId ? eq(hubRunSpend.campaignId, campaignId) : undefined))
    .orderBy(hubRunSpend.createdAt)
    .limit(50);
  await Promise.all(
    open.map(async (r) => {
      const res = await hub(`/v1/projects/${encodeURIComponent(r.project)}/runs/${r.runId}`, { method: "GET" }).catch(() => null);
      if (!res?.ok) return;
      const run = (await res.json().catch(() => null)) as Record<string, unknown> | null;
      if (!run || typeof run !== "object") return;
      const spent = spentOf(run, freshTranslator());
      await db
        .update(hubRunSpend)
        .set({ costUsd: Math.max(r.costUsd, spent.costUsd), settled: isFinal(run.state), updatedAt: sql`now()` })
        .where(and(eq(hubRunSpend.project, r.project), eq(hubRunSpend.runId, r.runId)));
    }),
  );
}

// The Budgets screen.

export interface BudgetView extends Budget {
  name: string;
  spentUsd: number;
  grantedUsd: number;
  percent: number;
  requests: OverrunView[];
}

export interface OverrunView {
  id: string;
  level: BudgetLevel;
  subject: string;
  period: Period;
  amountUsd: number;
  reason: string;
  requestedBy: string;
  requester: string;
  status: "open" | "approved" | "declined";
  decidedBy: string | null;
  createdAt: string;
  decidedAt: string | null;
}

export interface AlertView {
  id: string;
  level: BudgetLevel;
  subject: string;
  name: string;
  period: Period;
  threshold: number;
  spentUsd: number;
  limitUsd: number;
  at: string;
}

export async function budgetViews(db: Db, period: Period, now: Date): Promise<BudgetView[]> {
  const list = (await listBudgets(db)).filter((b) => b.period === period);
  const start = periodStart(period, now);
  const reqs = await db
    .select({ r: budgetOverruns, requester: members.displayName })
    .from(budgetOverruns)
    .leftJoin(members, eq(members.hubLogin, budgetOverruns.requestedBy))
    .where(and(eq(budgetOverruns.period, period), eq(budgetOverruns.periodStart, start)))
    .orderBy(desc(budgetOverruns.createdAt));
  const states = await statesOf(db, list, now);
  return Promise.all(
    states.map(async (s) => ({
      ...s.budget,
      name: await nameOf(db, s.budget.level, s.budget.subject),
      spentUsd: s.spentUsd,
      grantedUsd: s.grantedUsd,
      percent: percentOf(s),
      requests: reqs.filter((q) => q.r.level === s.budget.level && q.r.subject === s.budget.subject).map((q) => overrunView(q.r, q.requester)),
    })),
  );
}

function overrunView(r: typeof budgetOverruns.$inferSelect, requester: string | null): OverrunView {
  return {
    id: r.id,
    level: r.level,
    subject: r.subject,
    period: r.period,
    amountUsd: r.amountUsd,
    reason: r.reason,
    requestedBy: r.requestedBy,
    requester: requester ?? r.requestedBy,
    status: r.status,
    decidedBy: r.decidedBy,
    createdAt: r.createdAt.toISOString(),
    decidedAt: r.decidedAt?.toISOString() ?? null,
  };
}

export async function recentAlerts(db: Db, limit = 20): Promise<AlertView[]> {
  const rows = await db.select().from(budgetAlerts).orderBy(desc(budgetAlerts.createdAt), desc(budgetAlerts.threshold)).limit(limit);
  return Promise.all(
    rows.map(async (r) => ({
      id: r.id,
      level: r.level,
      subject: r.subject,
      name: await nameOf(db, r.level, r.subject),
      period: r.period,
      threshold: r.threshold,
      spentUsd: r.spentUsd,
      limitUsd: r.limitUsd,
      at: r.createdAt.toISOString(),
    })),
  );
}

/** The subjects a budget may be set on, for the screen's picker: the spaces, campaigns, members, connectors and the
 * routes' tasks. */
export async function subjects(db: Db): Promise<Record<Exclude<BudgetLevel, "workspace">, { id: string; name: string }[]>> {
  const [sp, ca, me] = await Promise.all([
    db.select({ id: spaces.id, name: spaces.name }).from(spaces).orderBy(spaces.name),
    db.select({ id: campaigns.id, name: campaigns.title }).from(campaigns).orderBy(desc(campaigns.createdAt)).limit(200),
    db.select({ id: members.hubLogin, name: members.displayName }).from(members).where(eq(members.status, "active")).orderBy(members.displayName),
  ]);
  const { CONNECTORS } = await import("../connectors/registry");
  return {
    space: sp,
    campaign: ca,
    person: me,
    connector: [...CONNECTORS.filter((c) => c.route === "adapter").map((c) => ({ id: c.id, name: c.name })), { id: HUB_CONNECTOR, name: "hub runs" }],
    agent: ROUTE_SLOTS.map((s) => ({ id: s.id, name: s.id })),
  };
}

export interface BudgetInput {
  level: BudgetLevel;
  subject: string;
  period: Period;
  limitUsd: number;
  thresholds: number[];
  atLimit: AtLimit;
}

async function checkSubject(db: Db, level: BudgetLevel, subject: string): Promise<void> {
  if (level === "workspace") {
    if (subject !== "") throw new BudgetError(400, "the workspace budget has no subject");
    return;
  }
  const all = await subjects(db);
  const known = level === "agent" ? all.agent.some((s) => s.id === subject) || /^[a-z0-9][a-z0-9._-]{0,63}$/.test(subject) : all[level].some((s) => s.id === subject);
  if (!known) throw new BudgetError(404, `no ${level} ${subject}`);
}

/** Set a budget. A monthly connector or agent budget writes the cap of the Connectors screen, which stays where the
 * gate of every call reads it. Written to the audit log. */
export async function saveBudget(db: Db, by: Actor, b: BudgetInput): Promise<void> {
  await checkSubject(db, b.level, b.subject);
  const name = await nameOf(db, b.level, b.subject);
  await db.transaction(async (tx) => {
    if (b.period === "month" && b.level === "connector" && b.subject !== HUB_CONNECTOR) {
      await tx
        .insert(connectorSettings)
        .values({ connector: b.subject, monthlyCapUsd: b.limitUsd, updatedBy: by.login })
        .onConflictDoUpdate({ target: connectorSettings.connector, set: { monthlyCapUsd: b.limitUsd, updatedBy: by.login, updatedAt: sql`now()` } });
    }
    if (b.period === "month" && b.level === "agent" && slotById(b.subject)) {
      const [row] = await tx.select().from(connectorRoutes).where(eq(connectorRoutes.slot, b.subject));
      const r = row ? routeOf(row, b.subject) : defaultRoute(b.subject);
      await tx
        .insert(connectorRoutes)
        .values({ slot: b.subject, primary: r.primary, fallback: r.fallback, maxLevel: r.maxLevel, monthlyCapUsd: b.limitUsd, updatedBy: by.login })
        .onConflictDoUpdate({ target: connectorRoutes.slot, set: { monthlyCapUsd: b.limitUsd, updatedBy: by.login, updatedAt: sql`now()` } });
    }
    const row = { limitUsd: b.limitUsd, thresholds: b.thresholds, atLimit: b.atLimit, updatedBy: by.login, updatedAt: sql`now()` };
    await tx
      .insert(budgets)
      .values({ level: b.level, subject: b.subject, period: b.period, ...row })
      .onConflictDoUpdate({ target: [budgets.level, budgets.subject, budgets.period], set: row });
    await audit(tx, {
      actor: by,
      category: "budget",
      action: "budget.set",
      target: `${b.level} ${name}, ${b.period}: ${b.limitUsd} USD, ${b.atLimit} at the limit`,
      result: "ok",
      detail: { level: b.level, subject: b.subject, period: b.period, limitUsd: b.limitUsd, thresholds: b.thresholds, atLimit: b.atLimit },
    });
  });
}

/** Remove a budget; a monthly connector or agent budget clears that cap. */
export async function deleteBudget(db: Db, by: Actor, b: Pick<Budget, "level" | "subject" | "period">): Promise<void> {
  const name = await nameOf(db, b.level, b.subject);
  await db.transaction(async (tx) => {
    if (b.period === "month" && b.level === "connector") {
      await tx.update(connectorSettings).set({ monthlyCapUsd: null, updatedBy: by.login, updatedAt: sql`now()` }).where(eq(connectorSettings.connector, b.subject));
    }
    if (b.period === "month" && b.level === "agent" && slotById(b.subject)) {
      const r = defaultRoute(b.subject);
      await tx
        .insert(connectorRoutes)
        .values({ slot: b.subject, primary: r.primary, fallback: r.fallback, maxLevel: r.maxLevel, monthlyCapUsd: null, updatedBy: by.login })
        .onConflictDoUpdate({ target: connectorRoutes.slot, set: { monthlyCapUsd: null, updatedBy: by.login, updatedAt: sql`now()` } });
    }
    await tx.delete(budgets).where(and(eq(budgets.level, b.level), eq(budgets.subject, b.subject), eq(budgets.period, b.period)));
    await audit(tx, { actor: by, category: "budget", action: "budget.delete", target: `${b.level} ${name}, ${b.period}`, result: "warn", detail: { ...b } });
  });
}

/** A person asks for more on a budget in its current period; one open request per budget and period. */
export async function requestOverrun(
  db: Db,
  by: Actor,
  r: { level: BudgetLevel; subject: string; period: Period; amountUsd: number; reason: string; campaignId: string | null },
  now = new Date(),
): Promise<string> {
  if (!(await listBudgets(db)).some((b) => b.level === r.level && b.subject === r.subject && b.period === r.period)) {
    throw new BudgetError(404, "no such budget");
  }
  if (r.campaignId && !(await db.select({ id: campaigns.id }).from(campaigns).where(eq(campaigns.id, r.campaignId))).length) {
    throw new BudgetError(404, "no such campaign");
  }
  const made = await db
    .insert(budgetOverruns)
    .values({ ...r, periodStart: periodStart(r.period, now), requestedBy: by.login })
    .onConflictDoNothing()
    .returning({ id: budgetOverruns.id });
  if (!made.length) throw new BudgetError(409, "an overrun request for this budget is already open");
  await audit(db, {
    actor: by,
    category: "budget",
    action: "overrun.request",
    target: `${r.level} ${await nameOf(db, r.level, r.subject)}: ${r.amountUsd} USD`,
    result: "warn",
    detail: { ...r },
  });
  return made[0]!.id;
}

/** Approve (with the amount asked, or another) or decline an open request: an approval raises the budget's limit by
 * its amount until the period ends. Nobody answers their own request. */
export async function decideOverrun(db: Db, by: Actor, id: string, approve: boolean, amountUsd?: number): Promise<OverrunView> {
  return db.transaction(async (tx) => {
    const [cur] = await tx.select().from(budgetOverruns).where(eq(budgetOverruns.id, id)).for("update");
    if (!cur) throw new BudgetError(404, "no such request");
    if (cur.status !== "open") throw new BudgetError(409, `the request was already ${cur.status}`);
    if (cur.requestedBy.toLowerCase() === by.login.toLowerCase()) throw new BudgetError(403, "a request is answered by someone else than who made it");
    const [row] = await tx
      .update(budgetOverruns)
      .set({ status: approve ? "approved" : "declined", amountUsd: approve && amountUsd !== undefined ? amountUsd : cur.amountUsd, decidedBy: by.login, decidedAt: sql`now()` })
      .where(eq(budgetOverruns.id, id))
      .returning();
    await audit(tx, {
      actor: by,
      category: "budget",
      action: approve ? "overrun.approve" : "overrun.decline",
      target: `${cur.level} ${cur.subject}: ${row!.amountUsd} USD`,
      result: approve ? "ok" : "warn",
      detail: { id, requestedBy: cur.requestedBy },
    });
    return overrunView(row!, null);
  });
}

// The ledger.

/** The newest rows the ledger screen lists; its totals and the CSV export count every row of the period. */
export const LEDGER_SHOWN = 2000;

export interface LedgerFilter {
  period: Period;
  at: Date;
  kind?: LedgerKind;
  /** The newest rows kept; null keeps them all (the CSV export). */
  limit?: number | null;
}

/** Every connector call that spent and every hub run of the period, newest first, with the names they go by. */
export async function ledgerRows(db: Db, f: LedgerFilter): Promise<LedgerRow[]> {
  const from = periodStart(f.period, f.at);
  const to = periodEnd(f.period, f.at);
  const limit = f.limit === undefined ? LEDGER_SHOWN : f.limit;
  const callQ = db
    .select({ c: connectorCalls, campaign: campaigns.title, person: members.displayName })
    .from(connectorCalls)
    .leftJoin(campaigns, eq(campaigns.id, connectorCalls.campaignId))
    .leftJoin(members, eq(members.hubLogin, connectorCalls.createdBy))
    .where(and(inArray(connectorCalls.status, SPENDING), gte(connectorCalls.createdAt, from), lt(connectorCalls.createdAt, to)))
    .orderBy(desc(connectorCalls.createdAt));
  const runQ = db
    .select({ r: hubRunSpend, campaign: campaigns.title, person: members.displayName })
    .from(hubRunSpend)
    .leftJoin(campaigns, eq(campaigns.id, hubRunSpend.campaignId))
    .leftJoin(members, eq(members.hubLogin, hubRunSpend.login))
    .where(and(gte(hubRunSpend.createdAt, from), lt(hubRunSpend.createdAt, to)))
    .orderBy(desc(hubRunSpend.createdAt));
  const [calls, runs] = await Promise.all([
    f.kind === "run" ? [] : limit === null ? callQ : callQ.limit(limit),
    f.kind === "call" ? [] : limit === null ? runQ : runQ.limit(limit),
  ]);
  const rows: LedgerRow[] = [
    ...calls.map(({ c, campaign, person }) => ({
      id: c.id,
      at: c.createdAt.toISOString(),
      kind: "call" as const,
      connector: c.connector,
      agent: c.slot,
      what: `${connectorById(c.connector)?.name ?? c.connector}, ${c.model}`,
      detail: c.status === "pending" ? "running, estimated" : c.fallbackFrom ? `fallback from ${c.fallbackFrom}` : (c.slot ?? ""),
      campaignId: c.campaignId,
      campaign,
      login: c.createdBy,
      person,
      costUsd: c.costUsd,
    })),
    ...runs.map(({ r, campaign, person }) => ({
      id: `${r.project}:${r.runId}`,
      at: r.createdAt.toISOString(),
      kind: "run" as const,
      connector: HUB_CONNECTOR,
      agent: r.agent,
      what: r.title,
      detail: `run ${r.runId}`,
      campaignId: r.campaignId,
      campaign,
      login: r.login,
      person,
      costUsd: r.costUsd,
    })),
  ];
  rows.sort((a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : 0));
  return limit === null ? rows : rows.slice(0, limit);
}

/** The period's spend summed in the database by connector, agent, campaign or person: every call and run counts,
 * however many the ledger shows. */
export async function ledgerTotals(db: Db, f: Omit<LedgerFilter, "limit">, by: LedgerGroup): Promise<LedgerTotal[]> {
  const from = periodStart(f.period, f.at);
  const to = periodEnd(f.period, f.at);
  const callKey: [SQL<string | null>, SQL<string | null>] =
    by === "connector"
      ? [sql`${connectorCalls.connector}`, sql`${connectorCalls.connector}`]
      : by === "agent"
        ? [sql`${connectorCalls.slot}`, sql`${connectorCalls.slot}`]
        : by === "campaign"
          ? [sql`${connectorCalls.campaignId}::text`, sql`${campaigns.title}`]
          : [sql`${connectorCalls.createdBy}`, sql`coalesce(${members.displayName}, ${connectorCalls.createdBy})`];
  const runKey: [SQL<string | null>, SQL<string | null>] =
    by === "connector"
      ? [sql`${HUB_CONNECTOR}`, sql`${HUB_CONNECTOR}`]
      : by === "agent"
        ? [sql`${hubRunSpend.agent}`, sql`${hubRunSpend.agent}`]
        : by === "campaign"
          ? [sql`${hubRunSpend.campaignId}::text`, sql`${campaigns.title}`]
          : [sql`${hubRunSpend.login}`, sql`coalesce(${members.displayName}, ${hubRunSpend.login})`];
  const count = sql<number>`count(*)::int`;
  const [calls, runs] = await Promise.all([
    f.kind === "run"
      ? []
      : db
          .select({ key: callKey[0], label: callKey[1], n: count, cost: sql<number>`coalesce(sum(${connectorCalls.costUsd}), 0)::float8` })
          .from(connectorCalls)
          .leftJoin(campaigns, eq(campaigns.id, connectorCalls.campaignId))
          .leftJoin(members, eq(members.hubLogin, connectorCalls.createdBy))
          .where(and(inArray(connectorCalls.status, SPENDING), gte(connectorCalls.createdAt, from), lt(connectorCalls.createdAt, to)))
          .groupBy(callKey[0], callKey[1]),
    f.kind === "call"
      ? []
      : db
          .select({ key: runKey[0], label: runKey[1], n: count, cost: sql<number>`coalesce(sum(${hubRunSpend.costUsd}), 0)::float8` })
          .from(hubRunSpend)
          .leftJoin(campaigns, eq(campaigns.id, hubRunSpend.campaignId))
          .leftJoin(members, eq(members.hubLogin, hubRunSpend.login))
          .where(and(gte(hubRunSpend.createdAt, from), lt(hubRunSpend.createdAt, to)))
          .groupBy(runKey[0], runKey[1]),
  ]);
  const part = (x: { key: string | null; label: string | null; n: number; cost: number }, run: boolean): LedgerTotal => ({
    key: x.key ?? "",
    label: x.label ?? "-",
    calls: run ? 0 : x.n,
    runs: run ? x.n : 0,
    costUsd: Number(x.cost),
  });
  return mergeTotals([...calls.map((x) => part(x, false)), ...runs.map((x) => part(x, true))]);
}
