import { and, asc, eq, inArray } from "drizzle-orm";
import type { Db } from "@/db/client";
import { creativeSteps, reviewHistory, reviewPins, spaces } from "@/db/schema";
import { checkBrain } from "../brain/check";
import { loadBrain } from "../brain/store";
import { sopOf } from "../create/flow";
import { headOf } from "../create/proofing";
import { versionsOf, type Campaign } from "../create/store";
import { inspectText, type HubCall, type Inspection } from "../dlp";
import { runGates } from "./gates";
import { signoffState, type Signature } from "./signoff";

/** A step counts as filled once its notes, or any other field of it, hold something. */
export function filled(payload: Record<string, unknown>): boolean {
  return Object.values(payload).some((v) =>
    typeof v === "string" ? v.trim() !== "" : v !== null && typeof v === "object" ? Object.keys(v).length > 0 : v !== undefined,
  );
}

/** The live version of each format of the campaign: what the gates check and the signers see. */
export async function headsOf(db: Db, campaignId: string) {
  const versions = await versionsOf(db, campaignId);
  const formats = [...new Set(versions.map((v) => v.format))];
  return formats.map((f) => headOf(versions.filter((v) => v.format === f))).filter((v) => v !== null);
}

export async function signaturesOf(db: Db, campaignId: string): Promise<Signature[]> {
  const rows = await db
    .select({
      round: reviewHistory.round,
      tier: reviewHistory.tier,
      decision: reviewHistory.decision,
      actorId: reviewHistory.actorId,
      heads: reviewHistory.heads,
      note: reviewHistory.note,
    })
    .from(reviewHistory)
    .where(eq(reviewHistory.campaignId, campaignId))
    .orderBy(asc(reviewHistory.createdAt));
  return rows;
}

/** The seven gates and the sign-off of a campaign, as they stand now. `hub` is null when the space has no hub
 * project: the DLP gate then fails closed. */
export async function reviewOf(db: Db, campaign: Campaign, hub: HubCall | null) {
  const heads = await headsOf(db, campaign.id);
  const steps = await db
    .select({ step: creativeSteps.step, payload: creativeSteps.payload, score: creativeSteps.score })
    .from(creativeSteps)
    .where(eq(creativeSteps.campaignId, campaign.id));
  const [space] = await db.select({ id: spaces.id, name: spaces.name }).from(spaces).where(eq(spaces.id, campaign.spaceId));
  const brain = await loadBrain(db, space!);
  const text = heads
    .map((h) => [h.body, h.note].filter(Boolean).join("\n"))
    .filter(Boolean)
    .join("\n\n");
  let dlp: Inspection | null = null;
  if (hub && campaign.hubProject) {
    dlp = text ? await inspectText(hub, campaign.hubProject, text).catch(() => null) : { mode: "off", blocked: false, text, findings: [] };
  }
  const openPins = heads.length
    ? (
        await db
          .select({ id: reviewPins.id })
          .from(reviewPins)
          .where(and(inArray(reviewPins.versionId, heads.map((h) => h.id)), eq(reviewPins.resolved, 0)))
      ).length
    : 0;
  const gates = runGates({
    filledSteps: steps.filter((s) => filled(s.payload)).map((s) => s.step),
    angleTotal: steps.find((s) => s.step === "angle")?.score ?? null,
    brain: checkBrain(text, brain),
    dlp,
    formatsNeeded: [...(sopOf(campaign.sop)?.formats ?? [])],
    formatsDelivered: heads.map((h) => h.format),
    openPins,
  });
  const headIds = heads.map((h) => h.id);
  const signoff = signoffState(await signaturesOf(db, campaign.id), headIds);
  return { heads: heads.map((h) => ({ id: h.id, format: h.format, version: h.version })), headIds, gates, signoff };
}
