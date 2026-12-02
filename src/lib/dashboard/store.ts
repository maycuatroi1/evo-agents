import { and, asc, eq, inArray } from "drizzle-orm";
import type { Db } from "@/db/client";
import { campaigns, creativeSteps, deliverableVersions, popPrompts, promptUses, reviewHistory } from "@/db/schema";
import { imcPlanOf } from "../create/imc";
import type { CampaignFact } from "./metrics";

/** Each campaign of a space as the dashboard counts it. Its team is the team of the templates it used most. */
export async function campaignFacts(db: Db, spaceId: string): Promise<CampaignFact[]> {
  const rows = await db
    .select({ id: campaigns.id, createdAt: campaigns.createdAt })
    .from(campaigns)
    .where(eq(campaigns.spaceId, spaceId));
  if (rows.length === 0) return [];
  const ids = rows.map((r) => r.id);
  const [versions, signatures, uses, steps] = await Promise.all([
    db
      .select({ id: deliverableVersions.id, campaignId: deliverableVersions.campaignId, format: deliverableVersions.format, createdAt: deliverableVersions.createdAt })
      .from(deliverableVersions)
      .where(inArray(deliverableVersions.campaignId, ids)),
    db
      .select({
        campaignId: reviewHistory.campaignId,
        round: reviewHistory.round,
        final: reviewHistory.final,
        decision: reviewHistory.decision,
        heads: reviewHistory.heads,
        createdAt: reviewHistory.createdAt,
      })
      .from(reviewHistory)
      .where(inArray(reviewHistory.campaignId, ids))
      .orderBy(asc(reviewHistory.createdAt)),
    db
      .select({ campaignId: promptUses.campaignId, team: popPrompts.teamSlug })
      .from(promptUses)
      .innerJoin(popPrompts, eq(popPrompts.id, promptUses.promptId))
      .where(inArray(promptUses.campaignId, ids)),
    db
      .select({ campaignId: creativeSteps.campaignId, payload: creativeSteps.payload })
      .from(creativeSteps)
      .where(and(inArray(creativeSteps.campaignId, ids), eq(creativeSteps.step, "research"))),
  ]);
  const formatOf = new Map(versions.map((v) => [v.id, v.format]));
  return rows.map((c) => {
    const mine = versions.filter((v) => v.campaignId === c.id);
    const firstVersionAt = mine.length ? new Date(Math.min(...mine.map((v) => v.createdAt.getTime()))) : null;
    const sigs = signatures.filter((s) => s.campaignId === c.id);
    const first = sigs.filter((s) => s.round === 1);
    const firstRound = first.some((s) => s.decision === "changes_requested")
      ? "returned"
      : first.some((s) => s.final && s.decision === "approved")
        ? "approved"
        : null;
    const approval = sigs.filter((s) => s.final && s.decision === "approved").at(-1);
    const teams = new Map<string, number>();
    for (const u of uses) if (u.campaignId === c.id && u.team) teams.set(u.team, (teams.get(u.team) ?? 0) + 1);
    const team = [...teams].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))[0]?.[0] ?? null;
    return {
      id: c.id,
      createdAt: c.createdAt,
      team,
      firstVersionAt,
      firstRound,
      approvedAt: approval?.createdAt ?? null,
      approvedFormats: approval ? [...new Set(approval.heads.map((h) => formatOf.get(h)).filter((f): f is string => Boolean(f)))] : [],
      usedTemplate: uses.some((u) => u.campaignId === c.id),
      ...(sigs.length ? { rounds: new Set(sigs.filter((s) => s.decision === "changes_requested").map((s) => s.round)).size } : {}),
      concepts: mine.length,
      ...claimsOf(steps.find((s) => s.campaignId === c.id)?.payload),
    };
  });
}

/** How many claims of a campaign's IMC plan, market and competitors, there are and how many rest on a source. */
function claimsOf(payload: Record<string, unknown> | undefined): { claims?: { total: number; sourced: number } } {
  const plan = imcPlanOf(payload);
  if (!plan) return {};
  const all = [...plan.market, ...plan.competitors.flatMap((c) => c.claims)];
  return { claims: { total: all.length, sourced: all.filter((c) => !c.unsourced && c.sources.length > 0).length } };
}
