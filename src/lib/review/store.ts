import { and, asc, eq, inArray } from "drizzle-orm";
import type { Db } from "@/db/client";
import { assets, campaigns, creativeSteps, gateJudgements, members, reviewHistory, reviewPins, spaces } from "@/db/schema";
import { assetUse, type UnlicensedPolicy } from "../assets/rights";
import { checkBrain } from "../brain/check";
import { loadBrain } from "../brain/store";
import { angleStateOf } from "../create/angle";
import { sopOf } from "../create/flow";
import { isDocFormat } from "../create/direction";
import { imcPlanOf } from "../create/imc";
import { headOf } from "../create/proofing";
import { versionsOf, type Campaign } from "../create/store";
import { inspectText, type HubCall, type Inspection } from "../dlp";
import { evaluateRules } from "../rules/model";
import { activeRules, imageVerdicts, recordHits, withFacts, type ImageAsk } from "../rules/store";
import { resolveConfig } from "./config";
import { isJudgement, runGates, type GateKey, type Judgement, type RightsCheck } from "./gates";
import { cachedInspection, missingReason, textHash, type DlpCheck } from "./dlp-check";
import type { OpenPin } from "./redo";
import { campaignStatus, signoffState, type Signature } from "./signoff";
import { VIDEO_FORMAT, openVideoPins } from "../video/review";
import { placeholderHits } from "./placeholders";
import { timecode as cutTimecode } from "../video/timeline";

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
      final: reviewHistory.final,
      label: reviewHistory.label,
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

/** The sign-off chain and the gates of a campaign: its own choice, else its space's, else the defaults. */
export async function reviewConfigOf(db: Db, campaignId: string) {
  const [row] = await db
    .select({ space: spaces.reviewConfig, campaign: campaigns.reviewConfig })
    .from(campaigns)
    .innerJoin(spaces, eq(spaces.id, campaigns.spaceId))
    .where(eq(campaigns.id, campaignId));
  return resolveConfig(row?.space ?? null, row?.campaign ?? null);
}

/** The usage rights of every asset the live versions carry, as they stand now under the space's unlicensed policy. */
export async function rightsOf(db: Db, heads: { assetId: string | null }[], policy: UnlicensedPolicy, now = new Date()): Promise<RightsCheck[]> {
  const ids = [...new Set(heads.map((h) => h.assetId).filter((x): x is string => Boolean(x)))];
  if (!ids.length) return [];
  const rows = await db
    .select({ name: assets.name, licence: assets.licence, expiresAt: assets.rightsExpiresAt, channels: assets.channels, regions: assets.regions })
    .from(assets)
    .where(inArray(assets.id, ids));
  return rows.map((a) => {
    const v = assetUse(a.name, a, { unlicensed: policy }, now);
    return { name: a.name, ok: v.ok, reason: v.ok ? v.warning : v.reason };
  });
}

/** The review agent's kept scores of the campaign, by gate. */
export async function judgementsOf(db: Db, campaignId: string): Promise<Partial<Record<GateKey, Judgement>>> {
  const rows = await db.select().from(gateJudgements).where(eq(gateJudgements.campaignId, campaignId));
  const out: Partial<Record<GateKey, Judgement>> = {};
  for (const r of rows) {
    out[r.gate] = {
      gate: r.gate,
      heads: r.heads,
      score: r.score,
      passed: r.passed,
      reason: r.reason,
      taskId: r.taskId,
      confirmedBy: r.confirmedBy,
      confirmedPassed: r.confirmedPassed,
      confirmNote: r.confirmNote,
    };
  }
  return out;
}

/** The open pins of the live versions, with their format and number: what a request for changes sends the crew. With
 * the campaign named, the open pins of its cut join the live video version's. */
export async function openPinsOf(db: Db, heads: { id: string; format: string; version: number }[], campaignId?: string): Promise<OpenPin[]> {
  if (!heads.length) return [];
  const rows = await db
    .select({ versionId: reviewPins.versionId, body: reviewPins.body })
    .from(reviewPins)
    .where(and(inArray(reviewPins.versionId, heads.map((h) => h.id)), eq(reviewPins.resolved, 0)))
    .orderBy(asc(reviewPins.createdAt));
  const pins = rows.map((r) => {
    const h = heads.find((x) => x.id === r.versionId)!;
    return { format: h.format, version: h.version, body: r.body };
  });
  const video = heads.find((h) => h.format === VIDEO_FORMAT);
  if (!video || !campaignId) return pins;
  const cut = await openVideoPins(db, campaignId);
  return [...pins, ...cut.map((p) => ({ format: video.format, version: video.version, body: `at ${cutTimecode(p.timeMs)}: ${p.body}` }))];
}

/** The gates and the sign-off of a campaign, as they stand now, on the chain and the gates its configuration names. A
 * view reads the kept DLP inspection while the text is unchanged and asks the hub nothing; `inspect` (a signature or an
 * explicit check) asks the hub again and keeps the answer. With no hub project, or no answer, the DLP gate fails
 * closed. The space's active brand rules check the live versions; `askImages` asks the image checks not answered yet,
 * through governed calls, and reads the ones running; a check with no verdict yet holds a blocking rule's version. */
export async function reviewOf(db: Db, campaign: Campaign, hub: HubCall | null, opts: { inspect?: boolean; askImages?: ImageAsk } = {}) {
  const heads = await headsOf(db, campaign.id);
  const config = await reviewConfigOf(db, campaign.id);
  const steps = await db
    .select({ step: creativeSteps.step, payload: creativeSteps.payload, score: creativeSteps.score })
    .from(creativeSteps)
    .where(eq(creativeSteps.campaignId, campaign.id));
  const [space] = await db.select({ id: spaces.id, name: spaces.name, policy: spaces.unlicensedPolicy }).from(spaces).where(eq(spaces.id, campaign.spaceId));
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
  const video = heads.find((h) => h.format === VIDEO_FORMAT);
  const openPins =
    (heads.length
      ? (
          await db
            .select({ id: reviewPins.id })
            .from(reviewPins)
            .where(and(inArray(reviewPins.versionId, heads.map((h) => h.id)), eq(reviewPins.resolved, 0)))
        ).length
      : 0) + (video ? (await openVideoPins(db, campaign.id)).length : 0);
  const rules = await activeRules(db, campaign.spaceId);
  const targets = await withFacts(db, rules, heads.map((h) => ({ ...h, campaignId: campaign.id })));
  const brandViolations = rules.length ? evaluateRules(rules, targets, await imageVerdicts(db, rules, targets, opts.askImages)) : [];
  const found = brandViolations.filter((v) => !v.unchecked);
  if (opts.inspect && found.length) {
    await recordHits(db, found.map((v) => ({ ruleId: v.ruleId, versionId: v.versionId, campaignId: campaign.id, outcome: v.onViolation, detail: v.detail })));
  }
  const headIds = heads.map((h) => h.id);
  const judging = config.gates.some(isJudgement);
  const judgements = judging ? await judgementsOf(db, campaign.id) : {};
  const confirmers = Object.values(judgements)
    .map((j) => j?.confirmedBy)
    .filter((x): x is string => Boolean(x));
  const names = confirmers.length
    ? Object.fromEntries((await db.select({ id: members.id, name: members.displayName }).from(members).where(inArray(members.id, confirmers))).map((m) => [m.id, m.name]))
    : {};
  const placeholders = placeholderHits(heads);
  const kpis = imcPlanOf(steps.find((s) => s.step === "research")?.payload)?.kpis ?? null;
  const gates = runGates(
    {
      filledSteps: steps.filter((s) => filled(s.payload)).map((s) => s.step),
      angleTotal: steps.find((s) => s.step === "angle")?.score ?? null,
      angleApproved: angleStateOf(steps.find((s) => s.step === "angle")).approved,
      brain: checkBrain(text, brain),
      dlp,
      dlpMissing: opts.inspect && canInspect ? "the hub's inspection is unavailable" : missingReason(campaign.dlpCheck, canInspect),
      formatsNeeded: [...(sopOf(campaign.sop)?.formats ?? [])],
      formatsDelivered: heads.map((h) => h.format),
      openPins,
      brandViolations,
      placeholders: placeholders.filter((p) => p.format === VIDEO_FORMAT).map((p) => p.token),
      copyPlaceholders: placeholders.filter((p) => p.format !== VIDEO_FORMAT),
      rights: config.gates.includes("rights") ? await rightsOf(db, heads, (space?.policy ?? "warn") as UnlicensedPolicy) : [],
      heads: headIds,
      judgements,
      kpis,
      names,
    },
    config.gates,
  );
  const signoff = signoffState(await signaturesOf(db, campaign.id), headIds, config.chain);
  return {
    heads: heads.map((h) => ({ id: h.id, format: h.format, version: h.version })),
    headIds,
    gates,
    signoff,
    brandViolations,
    placeholders,
    config: { chain: config.chain, gates: config.gates, source: config.source },
    kpis,
  };
}

/** Bring the campaign's status in line with the sign-off of its live versions, after they changed. */
export async function settleStatus(db: Db, campaign: { id: string; status: string }): Promise<string> {
  const heads = await headsOf(db, campaign.id);
  const { chain } = await reviewConfigOf(db, campaign.id);
  const state = signoffState(await signaturesOf(db, campaign.id), heads.map((h) => h.id), chain);
  const status = campaignStatus(state, campaign.status);
  if (status !== campaign.status) await db.update(campaigns).set({ status }).where(eq(campaigns.id, campaign.id));
  return status;
}
