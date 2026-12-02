import { and, asc, eq, inArray } from "drizzle-orm";
import type { Db } from "@/db/client";
import { campaigns, creativeSteps, reviewHistory, reviewPins, spaces } from "@/db/schema";
import { checkBrain } from "../brain/check";
import { loadBrain } from "../brain/store";
import { sopOf } from "../create/flow";
import { isDocFormat } from "../create/direction";
import { headOf } from "../create/proofing";
import { versionsOf, type Campaign } from "../create/store";
import { inspectText, type HubCall, type Inspection } from "../dlp";
import { evaluateRules } from "../rules/model";
import { activeRules, imageVerdicts, recordHits, type ImageAsk } from "../rules/store";
import { runGates } from "./gates";
import { cachedInspection, missingReason, textHash, type DlpCheck } from "./dlp-check";
import { campaignStatus, signoffState, type Signature } from "./signoff";

/** A step counts as filled once its notes, or any other field of it, hold something. */
export function filled(payload: Record<string, unknown>): boolean {
  return Object.values(payload).some((v) =>
    typeof v === "string" ? v.trim() !== "" : v !== null && typeof v === "object" ? Object.keys(v).length > 0 : v !== undefined,
  );
}

/** The live version of each format of the campaign: what the gates check and the signers see. */
export async function headsOf(db: Db, campaignId: string) {
  const versions = await versionsOf(db, campaignId);
  // The key message and the design briefs are versions too, but not deliverables: nobody signs them off.
  const formats = [...new Set(versions.map((v) => v.format))].filter((f) => !isDocFormat(f));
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

/** The text the DLP gate inspects: the bodies and notes of the live versions. */
export function deliverableText(heads: { body: string | null; note: string | null }[]): string {
  return heads
    .map((h) => [h.body, h.note].filter(Boolean).join("\n"))
    .filter(Boolean)
    .join("\n\n");
}

/** The seven gates and the sign-off of a campaign, as they stand now. A view reads the kept DLP inspection while the
 * text is unchanged and asks the hub nothing; `inspect` (a signature or an explicit check) asks the hub again and keeps
 * the answer. With no hub project, or no answer, the DLP gate fails closed. The space's active brand rules check the
 * live versions; `askImages` asks the image checks not answered yet, through governed calls, and reads the ones running;
 * a check with no verdict yet holds a blocking rule's version. */
export async function reviewOf(db: Db, campaign: Campaign, hub: HubCall | null, opts: { inspect?: boolean; askImages?: ImageAsk } = {}) {
  const heads = await headsOf(db, campaign.id);
  const steps = await db
    .select({ step: creativeSteps.step, payload: creativeSteps.payload, score: creativeSteps.score })
    .from(creativeSteps)
    .where(eq(creativeSteps.campaignId, campaign.id));
  const [space] = await db.select({ id: spaces.id, name: spaces.name }).from(spaces).where(eq(spaces.id, campaign.spaceId));
  const brain = await loadBrain(db, space!);
  const text = deliverableText(heads);
  const canInspect = Boolean(hub && campaign.hubProject);
  let dlp: Inspection | null = null;
  if (canInspect && !text) {
    dlp = { mode: "off", blocked: false, text, findings: [] };
  } else if (canInspect && opts.inspect) {
    dlp = await inspectText(hub!, campaign.hubProject!, text).catch(() => null);
    if (dlp) {
      const check: DlpCheck = { hash: textHash(text), inspection: { ...dlp, text: "" }, at: new Date().toISOString() };
      await db.update(campaigns).set({ dlpCheck: check }).where(eq(campaigns.id, campaign.id));
    }
  } else if (canInspect) {
    dlp = cachedInspection(campaign.dlpCheck, text);
  }
  const openPins = heads.length
    ? (
        await db
          .select({ id: reviewPins.id })
          .from(reviewPins)
          .where(and(inArray(reviewPins.versionId, heads.map((h) => h.id)), eq(reviewPins.resolved, 0)))
      ).length
    : 0;
  const rules = await activeRules(db, campaign.spaceId);
  const targets = heads.map((h) => ({ ...h, campaignId: campaign.id }));
  const brandViolations = rules.length ? evaluateRules(rules, targets, await imageVerdicts(db, rules, targets, opts.askImages)) : [];
  const found = brandViolations.filter((v) => !v.unchecked);
  if (opts.inspect && found.length) {
    await recordHits(db, found.map((v) => ({ ruleId: v.ruleId, versionId: v.versionId, campaignId: campaign.id, outcome: v.onViolation, detail: v.detail })));
  }
  const gates = runGates({
    filledSteps: steps.filter((s) => filled(s.payload)).map((s) => s.step),
    angleTotal: steps.find((s) => s.step === "angle")?.score ?? null,
    brain: checkBrain(text, brain),
    dlp,
    dlpMissing: opts.inspect && canInspect ? "the hub's inspection is unavailable" : missingReason(campaign.dlpCheck, canInspect),
    formatsNeeded: [...(sopOf(campaign.sop)?.formats ?? [])],
    formatsDelivered: heads.map((h) => h.format),
    openPins,
    brandViolations,
  });
  const headIds = heads.map((h) => h.id);
  const signoff = signoffState(await signaturesOf(db, campaign.id), headIds);
  return { heads: heads.map((h) => ({ id: h.id, format: h.format, version: h.version })), headIds, gates, signoff, brandViolations };
}

/** Bring the campaign's status in line with the sign-off of its live versions, after they changed. */
export async function settleStatus(db: Db, campaign: { id: string; status: string }): Promise<string> {
  const heads = await headsOf(db, campaign.id);
  const state = signoffState(await signaturesOf(db, campaign.id), heads.map((h) => h.id));
  const status = campaignStatus(state, campaign.status);
  if (status !== campaign.status) await db.update(campaigns).set({ status }).where(eq(campaigns.id, campaign.id));
  return status;
}
