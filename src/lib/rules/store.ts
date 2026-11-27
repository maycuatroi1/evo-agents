import { and, desc, eq, gt, inArray, sql } from "drizzle-orm";
import type { Db } from "@/db/client";
import { assets, brandRuleHits, brandRules, campaigns, deliverableVersions } from "@/db/schema";
import { governedCall, type ServiceDeps } from "../connectors/service";
import type { RouteTarget } from "../connectors/registry";
import { handleOf } from "../crew/profiles";
import { ROLE_DEFAULTS } from "../crew/roles";
import { dispatchInspected, type HubCall } from "../dlp";
import { HubError } from "../hub";
import {
  DRY_RUN_SIZE,
  parseTranslation,
  translationPrompt,
  type BrandRule,
  type Check,
  type ImageVerdict,
  type LockedAsset,
  type RuleTarget,
  type RuleTranslationRun,
  type Translation,
} from "./model";

export type RuleRow = typeof brandRules.$inferSelect;

export const asRule = (r: RuleRow): BrandRule => ({
  id: r.id,
  kind: r.kind,
  subtype: r.subtype,
  title: r.title,
  text: r.text,
  scope: r.scope,
  onViolation: r.onViolation,
  status: r.status,
  checks: r.checks,
  assetIds: r.assetIds,
});

/** The space's locks and rules, newest first, each with the blocks and warnings it gave in the last 30 days. */
export async function rulesOf(db: Db, spaceId: string, now = new Date()) {
  const rows = await db.select().from(brandRules).where(eq(brandRules.spaceId, spaceId)).orderBy(desc(brandRules.createdAt));
  if (rows.length === 0) return [];
  const since = new Date(now.getTime() - 30 * 86_400_000);
  const counts = await db
    .select({
      ruleId: brandRuleHits.ruleId,
      blocks: sql<number>`count(*) filter (where ${brandRuleHits.outcome} = 'block')::int`,
      warns: sql<number>`count(*) filter (where ${brandRuleHits.outcome} = 'warn')::int`,
    })
    .from(brandRuleHits)
    .where(and(inArray(brandRuleHits.ruleId, rows.map((r) => r.id)), gt(brandRuleHits.createdAt, since)))
    .groupBy(brandRuleHits.ruleId);
  return rows.map((r) => {
    const c = counts.find((x) => x.ruleId === r.id);
    return { ...r, blocks30: c?.blocks ?? 0, warns30: c?.warns ?? 0 };
  });
}

export async function activeRules(db: Db, spaceId: string): Promise<BrandRule[]> {
  const rows = await db.select().from(brandRules).where(and(eq(brandRules.spaceId, spaceId), eq(brandRules.status, "active")));
  return rows.map(asRule);
}

/** The assets the space's active locks keep from every connector call. */
export async function lockedAssetsOf(db: Db, spaceId: string): Promise<LockedAsset[]> {
  const rules = (await activeRules(db, spaceId)).filter((r) => r.assetIds.length > 0 && r.checks.some((c) => c.kind === "kept_out"));
  const ids = [...new Set(rules.flatMap((r) => r.assetIds))];
  if (ids.length === 0) return [];
  const rows = await db.select({ id: assets.id, objectKey: assets.objectKey, name: assets.name }).from(assets).where(and(inArray(assets.id, ids), eq(assets.spaceId, spaceId)));
  return rules.flatMap((r) => rows.filter((a) => r.assetIds.includes(a.id)).map((a) => ({ ...a, ruleId: r.id, ruleTitle: r.title })));
}

/** The attached assets of the space, by id: the ones a rule may name. */
export async function spaceAssets(db: Db, spaceId: string, ids: string[]) {
  if (ids.length === 0) return [];
  return db.select({ id: assets.id, name: assets.name, objectKey: assets.objectKey }).from(assets).where(and(inArray(assets.id, ids), eq(assets.spaceId, spaceId)));
}

/** The space's latest versions, newest first: what a dry run reads. */
export async function latestVersionsOf(db: Db, spaceId: string, n = DRY_RUN_SIZE) {
  const rows = await db
    .select({
      id: deliverableVersions.id,
      campaignId: deliverableVersions.campaignId,
      campaign: campaigns.title,
      format: deliverableVersions.format,
      version: deliverableVersions.version,
      body: deliverableVersions.body,
      note: deliverableVersions.note,
      assetId: deliverableVersions.assetId,
    })
    .from(deliverableVersions)
    .innerJoin(campaigns, eq(campaigns.id, deliverableVersions.campaignId))
    .where(and(eq(campaigns.spaceId, spaceId), eq(deliverableVersions.reverted, false)))
    .orderBy(desc(deliverableVersions.createdAt))
    .limit(n);
  return rows;
}

/** Asks one image check of one version: the answer the governed call gave, never a guess. */
export type ImageChecker = (rule: BrandRule, check: Extract<Check, { kind: "image" }>, v: RuleTarget & { campaignId: string }) => Promise<ImageVerdict & { callId: string | null }>;

/** The image verdicts of the rules on the versions: the kept ones, and with `check`, the missing ones asked and kept. */
export async function imageVerdicts(db: Db, rules: BrandRule[], versions: (RuleTarget & { campaignId: string })[], check?: ImageChecker): Promise<ImageVerdict[]> {
  const withImage = rules.filter((r) => r.checks.some((c) => c.kind === "image"));
  const targets = versions.filter((v) => v.assetId);
  if (withImage.length === 0 || targets.length === 0) return [];
  const kept = await db
    .select({ ruleId: brandRuleHits.ruleId, versionId: brandRuleHits.versionId, outcome: brandRuleHits.outcome, detail: brandRuleHits.detail })
    .from(brandRuleHits)
    .where(and(inArray(brandRuleHits.ruleId, withImage.map((r) => r.id)), inArray(brandRuleHits.versionId, targets.map((v) => v.id))));
  const out: ImageVerdict[] = [...kept];
  if (!check) return out;
  for (const rule of withImage) {
    for (const v of targets) {
      if (kept.some((k) => k.ruleId === rule.id && k.versionId === v.id && k.outcome !== "unchecked")) continue;
      for (const c of rule.checks) {
        if (c.kind !== "image") continue;
        const verdict = await check(rule, c, v);
        out.push(verdict);
        await db
          .insert(brandRuleHits)
          .values({ ruleId: rule.id, versionId: v.id, campaignId: v.campaignId, outcome: verdict.outcome, detail: verdict.detail, callId: verdict.callId })
          .onConflictDoUpdate({ target: [brandRuleHits.ruleId, brandRuleHits.versionId], set: { outcome: verdict.outcome, detail: verdict.detail, callId: verdict.callId } });
        if (verdict.outcome !== "pass") break;
      }
    }
  }
  return out;
}

/** Keep what the review found: one row per rule and version, for the 30-day count. */
export async function recordHits(db: Db, hits: { ruleId: string; versionId: string; campaignId: string; outcome: "block" | "warn"; detail: string }[]) {
  for (const h of hits) {
    await db
      .insert(brandRuleHits)
      .values(h)
      .onConflictDoUpdate({ target: [brandRuleHits.ruleId, brandRuleHits.versionId], set: { outcome: h.outcome, detail: h.detail } });
  }
}

/** The answer of an image check, read from a governed call: a sandbox call passes and says so; a live call that gives
 * no text verdict leaves the check unchecked, a warning that blocks nothing. */
export function readImageAnswer(rule: BrandRule, result: Awaited<ReturnType<typeof governedCall>>): Pick<ImageVerdict, "outcome" | "detail"> {
  if (result.status === "sandbox") return { outcome: "pass", detail: "sandbox: no outside model was called" };
  if (result.status !== "ok" || !result.text) return { outcome: "unchecked", detail: result.status === "refused" ? result.message : `the image check is ${result.status}` };
  if (/\bFAIL\b/i.test(result.text)) return { outcome: rule.onViolation, detail: result.text.replace(/\s+/g, " ").trim().slice(0, 200) };
  return /\bPASS\b/i.test(result.text) ? { outcome: "pass", detail: null } : { outcome: "unchecked", detail: "the image check gave no verdict" };
}

/** Image checks as governed calls: the route's image model, as Brand Guardian's task, with the version's image. */
export function governedImageChecker(
  deps: ServiceDeps,
  ctx: { spaceId: string; hubProject: string | null; login: string; memberId: string; target: RouteTarget | null; imageUrl: (assetId: string) => Promise<string | null> },
): ImageChecker {
  return async (rule, check, v) => {
    const imageUrl = v.assetId ? await ctx.imageUrl(v.assetId) : null;
    const result = await governedCall(deps, {
      slot: "brand_guardian.brain",
      target: ctx.target ?? undefined,
      spaceId: ctx.spaceId,
      hubProject: ctx.hubProject,
      campaignId: v.campaignId,
      prompt: `Brand check "${rule.title}" on a ${v.format}: ${check.question} Answer PASS or FAIL, then the reason.`,
      level: "internal",
      request: imageUrl ? { imageUrl } : undefined,
      login: ctx.login,
      memberId: ctx.memberId,
    });
    return { ruleId: rule.id, versionId: v.id, callId: result.callId, ...readImageAnswer(rule, result) };
  };
}

/** Start Brand Guardian's translation as a task run of the space's hub project, through the DLP inspection; its own
 * profile of the space runs it, or the project's default before pnpm crew:sync made one. */
export async function startTranslation(hub: HubCall, project: string, spaceSlug: string, rule: { id: string; text: string }, attached: { id: string; name: string }[]): Promise<RuleTranslationRun> {
  const out = await dispatchInspected(hub, project, translationPrompt(rule.text, attached), async (cleared) => {
    const run = (profile: string | null) =>
      hub(`/v1/projects/${encodeURIComponent(project)}/task-runs`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ task: cleared, title: "Brand Guardian: translate a brand rule", ...(profile ? { profile } : {}), input: { rule: rule.id, assets: attached.length } }),
      });
    let res = await run(handleOf(spaceSlug, ROLE_DEFAULTS.brand_guardian.slug));
    if (res.status === 404) res = await run(null);
    if (!res.ok) throw new HubError(res.status, `the hub refused the translation run (${res.status})`);
    return (await res.json()) as { task_id: number; state: string };
  });
  if (out.status === "blocked") return { mode: "hub", taskId: null, state: "blocked", error: "blocked by the DLP policy" };
  return { mode: "hub", taskId: String(out.result.task_id), state: out.result.state };
}

/** A hub translation read again from its task run: the translation once its output holds one. */
export async function refreshTranslation(hub: HubCall, project: string, run: RuleTranslationRun): Promise<{ run: RuleTranslationRun; translation: Translation | null }> {
  if (run.mode !== "hub" || !run.taskId) return { run, translation: null };
  const res = await hub(`/v1/projects/${encodeURIComponent(project)}/task-runs/${run.taskId}`, { method: "GET" });
  if (!res.ok) return { run, translation: null };
  const body = (await res.json()) as { state?: string; output?: string | null };
  const translation = parseTranslation(body.output);
  const state = body.state ?? run.state;
  const ended = ["done", "completed", "failed", "cancelled", "error"].includes(state);
  return { run: { ...run, state, error: ended && !translation ? "Brand Guardian gave no translation" : null }, translation };
}
