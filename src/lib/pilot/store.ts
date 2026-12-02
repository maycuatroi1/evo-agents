import { and, desc, eq, gte, inArray, lt, sql } from "drizzle-orm";
import type { Db } from "@/db/client";
import { campaigns, connectorCalls, hubRunSpend, pilots, reviewHistory, signoffRatings, spaces } from "@/db/schema";
import { listBudgets } from "../budgets/store";
import { campaignFacts } from "../dashboard/store";
import {
  BLANK_BASELINE,
  approvedDeliverables,
  ceilingFor,
  isPilotMetric,
  pilotFigures,
  summarize,
  type PilotBaseline,
  type PilotReport,
  type PilotTargets,
} from "./metrics";

export class PilotError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export type PilotRow = typeof pilots.$inferSelect;

export async function listPilots(db: Db): Promise<PilotRow[]> {
  return db.select().from(pilots).orderBy(desc(pilots.createdAt));
}

export async function getPilot(db: Db, id: string): Promise<PilotRow | null> {
  const [row] = await db.select().from(pilots).where(eq(pilots.id, id));
  return row ?? null;
}

const num = (v: unknown, max = 1e9): number | null | undefined => {
  if (v === null || v === "") return null;
  if (typeof v !== "number" || !Number.isFinite(v) || v < 0 || v > max) return undefined;
  return v;
};

/** The baseline as a request gives it; a PilotError names what is wrong. Missing parts take the blank baseline. */
export function cleanBaseline(v: unknown): PilotBaseline {
  const o = (v && typeof v === "object" ? v : {}) as Record<string, unknown>;
  const fields = ["timeToConceptHours", "revisionRounds", "conceptsPerBrief", "usdRate"] as const;
  const out: PilotBaseline = { ...BLANK_BASELINE };
  for (const f of fields) {
    const n = num(o[f] ?? null);
    if (n === undefined) throw new PilotError(400, `bad baseline: ${f}`);
    out[f] = n;
  }
  const prices = (o.outsourcePrice && typeof o.outsourcePrice === "object" ? o.outsourcePrice : {}) as Record<string, unknown>;
  for (const [fmt, p] of Object.entries(prices)) {
    const n = num(p);
    if (n === undefined || n === null || !/^[\w.-]{1,40}$/.test(fmt)) throw new PilotError(400, `bad baseline: price of ${fmt}`);
    out.outsourcePrice[fmt] = n;
  }
  if (o.currency !== undefined && (typeof o.currency !== "string" || o.currency.length > 12)) throw new PilotError(400, "bad baseline: currency");
  out.currency = typeof o.currency === "string" ? o.currency.trim() : "";
  return out;
}

export function cleanTargets(v: unknown): PilotTargets {
  const o = (v && typeof v === "object" ? v : {}) as Record<string, unknown>;
  const out: PilotTargets = {};
  for (const [k, x] of Object.entries(o)) {
    if (x === null || x === "") continue;
    const n = num(x);
    if (!isPilotMetric(k) || n === undefined || n === null) throw new PilotError(400, `bad target: ${k}`);
    out[k] = n;
  }
  return out;
}

export interface PilotInput {
  name: string;
  spaceIds: string[];
  startsOn: Date;
  endsOn: Date;
  baseline: PilotBaseline;
  targets: PilotTargets;
}

export async function savePilot(db: Db, by: string, input: PilotInput, id?: string): Promise<PilotRow> {
  if (!input.name.trim() || input.name.length > 120) throw new PilotError(400, "name: 1 to 120 characters");
  if (input.spaceIds.length === 0) throw new PilotError(400, "choose at least one brand space");
  if (!(input.startsOn < input.endsOn)) throw new PilotError(400, "the end date must come after the start");
  const found = await db.select({ id: spaces.id }).from(spaces).where(inArray(spaces.id, input.spaceIds));
  if (found.length !== new Set(input.spaceIds).size) throw new PilotError(400, "unknown brand space");
  const values = { ...input, name: input.name.trim(), spaceIds: [...new Set(input.spaceIds)], updatedBy: by, updatedAt: new Date() };
  if (!id) return (await db.insert(pilots).values(values).returning())[0]!;
  const [row] = await db.update(pilots).set(values).where(eq(pilots.id, id)).returning();
  if (!row) throw new PilotError(404, "no such pilot");
  return row;
}

/** Records the score a signer gave their latest signature on a campaign; a second score replaces the first. */
export async function rateSignoff(db: Db, campaignId: string, actorId: string, score: number): Promise<void> {
  if (!Number.isInteger(score) || score < 1 || score > 5) throw new PilotError(400, "score: a whole number from 1 to 5");
  const [mine] = await db
    .select({ round: reviewHistory.round, tier: reviewHistory.tier })
    .from(reviewHistory)
    .where(and(eq(reviewHistory.campaignId, campaignId), eq(reviewHistory.actorId, actorId)))
    .orderBy(desc(reviewHistory.createdAt))
    .limit(1);
  if (!mine) throw new PilotError(409, "you have not signed this campaign");
  await db
    .insert(signoffRatings)
    .values({ campaignId, round: mine.round, tier: mine.tier, actorId, score })
    .onConflictDoUpdate({ target: [signoffRatings.campaignId, signoffRatings.round, signoffRatings.tier], set: { score } });
}

/** The pilot's report for [from, to): the dashboard's facts of each space, joined with what the ledger, the DLP and the
 * sign-off ratings say, judged against the pilot's targets. */
export async function pilotReport(db: Db, pilot: PilotRow, from: Date, to: Date): Promise<PilotReport> {
  const w = { from, to };
  const ids = pilot.spaceIds;
  const names = ids.length ? await db.select({ id: spaces.id, name: spaces.name }).from(spaces).where(inArray(spaces.id, ids)) : [];
  const [factLists, blocked, calls, runs, ratings, budgets] = await Promise.all([
    Promise.all(ids.map((id) => campaignFacts(db, id))),
    ids.length
      ? db
          .select({ n: sql<number>`count(*)::int` })
          .from(connectorCalls)
          .where(and(inArray(connectorCalls.spaceId, ids), eq(connectorCalls.status, "blocked"), gte(connectorCalls.createdAt, from), lt(connectorCalls.createdAt, to)))
      : [{ n: 0 }],
    ids.length
      ? db
          .select({ s: sql<number>`coalesce(sum(${connectorCalls.costUsd}), 0)::float8` })
          .from(connectorCalls)
          .where(and(inArray(connectorCalls.spaceId, ids), inArray(connectorCalls.status, ["ok", "pending"]), gte(connectorCalls.createdAt, from), lt(connectorCalls.createdAt, to)))
      : [{ s: 0 }],
    ids.length
      ? db
          .select({ s: sql<number>`coalesce(sum(${hubRunSpend.costUsd}), 0)::float8` })
          .from(hubRunSpend)
          .where(and(inArray(hubRunSpend.spaceId, ids), gte(hubRunSpend.createdAt, from), lt(hubRunSpend.createdAt, to)))
      : [{ s: 0 }],
    ids.length
      ? db
          .select({ score: signoffRatings.score })
          .from(signoffRatings)
          .innerJoin(campaigns, eq(campaigns.id, signoffRatings.campaignId))
          .where(and(inArray(campaigns.spaceId, ids), gte(signoffRatings.createdAt, from), lt(signoffRatings.createdAt, to)))
      : [],
    listBudgets(db),
  ]);
  const facts = factLists.flat();
  const forSpaces = budgets.filter((b) => b.level === "space" && ids.includes(b.subject));
  const ceilingUsd = ceilingFor(forSpaces.length ? forSpaces : budgets.filter((b) => b.level === "workspace"), w);
  const aiCostUsd = Math.round(((calls[0]?.s ?? 0) + (runs[0]?.s ?? 0)) * 1e6) / 1e6;
  const figures = pilotFigures(facts, w, pilot.baseline, pilot.targets, {
    dlpBlocked: blocked[0]?.n ?? 0,
    aiCostUsd,
    ceilingUsd,
    ratings: ratings.map((r) => r.score),
  });
  const { met, measured } = summarize(figures);
  return {
    pilot: { id: pilot.id, name: pilot.name },
    spaces: names.map((n) => n.name),
    from: from.toISOString(),
    to: to.toISOString(),
    campaigns: facts.filter((f) => f.createdAt >= from && f.createdAt < to).length,
    approvedDeliverables: approvedDeliverables(facts, w, pilot.baseline.outsourcePrice).count,
    aiCostUsd,
    ceilingUsd,
    currency: pilot.baseline.currency,
    figures,
    met,
    measured,
  };
}
