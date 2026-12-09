import { and, desc, eq, gt, inArray, notLike, sql } from "drizzle-orm";
import type { Db } from "@/db/client";
import { assets, brandRuleHits, brandRules, campaigns, deliverableVersions } from "@/db/schema";
import { governedCall, type ServiceDeps } from "../connectors/service";
import { handleOf } from "../crew/profiles";
import { ROLE_DEFAULTS } from "../crew/roles";
import { dispatchInspected, type HubCall } from "../dlp";
import { HubError } from "../hub";
import { bucket } from "../dam/bucket";
import { readObject } from "../dam/s3";
import { measureSvg, type ImageFacts } from "./measure";
import {
  DRY_RUN_SIZE,
  parseTranslation,
  translationPrompt,
  type BrandRule,
  type Check,
  type ImageVerdict,
  type LockedAsset,
  needsVision,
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
    .where(and(eq(brandRuleHits.source, "review"), inArray(brandRuleHits.ruleId, rows.map((r) => r.id)), gt(brandRuleHits.createdAt, since)))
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
    .where(and(eq(campaigns.spaceId, spaceId), eq(deliverableVersions.reverted, false), notLike(deliverableVersions.format, "doc:%")))
    .orderBy(desc(deliverableVersions.createdAt))
    .limit(n);
  return rows;
}

/** The largest still read back to be measured. */
const MAX_MEASURED_BYTES = 8 * 1024 * 1024;

/** The versions, each with its still measured when the still is an SVG; a raster image or a file that cannot be read
 * stays unmeasured, and goes to the vision check. Reads nothing when no rule makes a measured check. */
export async function withFacts<V extends RuleTarget>(db: Db, rules: BrandRule[], versions: V[]): Promise<V[]> {
  const measuring = rules.some((r) => r.checks.some((c) => c.kind === "palette_match" || c.kind === "fonts_only" || c.kind === "safe_margin"));
  const ids = [...new Set(versions.map((v) => v.assetId).filter((x): x is string => Boolean(x)))];
  if (!measuring || !ids.length) return versions;
  const svgs = await db
    .select({ id: assets.id, key: assets.objectKey })
    .from(assets)
    .where(and(inArray(assets.id, ids), eq(assets.contentType, "image/svg+xml")));
  if (!svgs.length) return versions;
  const facts = new Map<string, ImageFacts | null>();
  const b = await bucket().catch(() => null);
  if (!b) return versions;
  for (const a of svgs) {
    facts.set(a.id, await readObject(b, a.key, MAX_MEASURED_BYTES).then((bytes) => measureSvg(new TextDecoder().decode(bytes))).catch(() => null));
  }
  return versions.map((v) => (v.assetId && facts.has(v.assetId) ? { ...v, facts: facts.get(v.assetId) ?? null } : v));
}

/** Asks the image checks of one rule on one version as one governed call. It runs Brand Guardian on the hub, so it
 * answers later: the task run it started, or why it could not start. */
export type ImageChecker = (rule: BrandRule, checks: Extract<Check, { kind: "image" }>[], v: RuleTarget & { campaignId: string }) => Promise<{ callId: string | null; taskId: string | null; detail: string | null }>;

/** Reads the task run an image check started: running, answered in words, or ended without an answer. */
export type ImageReader = (taskId: string) => Promise<{ state: "running" } | { state: "done"; text: string | null } | { state: "failed"; error: string }>;

export interface ImageAsk {
  check: ImageChecker;
  read: ImageReader;
}

/** The image verdicts of the rules on the versions, as kept. With `ask` (a signature or an explicit check), a check
 * still running is read again, and one never asked, or whose run ended without a verdict, is asked; each answer is
 * kept. A view asks nothing: a check not answered stays unchecked, and an active blocking rule fails closed on it. */
export async function imageVerdicts(db: Db, rules: BrandRule[], versions: (RuleTarget & { campaignId: string })[], ask?: ImageAsk): Promise<ImageVerdict[]> {
  const withImage = rules.filter((r) => r.checks.some((c) => c.kind === "image"));
  const targets = versions.filter((v) => v.assetId);
  if (withImage.length === 0 || targets.length === 0) return [];
  const kept = await db
    .select({ ruleId: brandRuleHits.ruleId, versionId: brandRuleHits.versionId, outcome: brandRuleHits.outcome, detail: brandRuleHits.detail, taskId: brandRuleHits.taskId })
    .from(brandRuleHits)
    .where(and(eq(brandRuleHits.source, "image"), inArray(brandRuleHits.ruleId, withImage.map((r) => r.id)), inArray(brandRuleHits.versionId, targets.map((v) => v.id))));
  if (!ask) return kept.map((k) => ({ ruleId: k.ruleId, versionId: k.versionId, outcome: k.outcome, detail: k.detail }));
  const out: ImageVerdict[] = [];
  for (const rule of withImage) {
    for (const v of targets) {
      if (!needsVision(rule, v)) continue;
      const k = kept.find((x) => x.ruleId === rule.id && x.versionId === v.id);
      if (k && k.outcome !== "unchecked") {
        out.push({ ruleId: rule.id, versionId: v.id, outcome: k.outcome, detail: k.detail });
        continue;
      }
      let row: { outcome: ImageVerdict["outcome"]; detail: string | null; taskId: string | null; callId?: string | null } | null = null;
      if (k?.taskId) {
        const run = await ask.read(k.taskId);
        if (run.state === "running") row = { outcome: "unchecked", detail: "Brand Guardian is still checking the image", taskId: k.taskId };
        else if (run.state === "done") {
          const answer = readImageAnswer(rule, run.text);
          // An answer without a verdict is asked again at the next check.
          row = { ...answer, taskId: answer.outcome === "unchecked" ? null : k.taskId };
        }
      }
      if (!row) {
        const started = await ask.check(rule, rule.checks.filter((c): c is Extract<Check, { kind: "image" }> => c.kind === "image"), v);
        row = { outcome: "unchecked", detail: started.detail ?? "Brand Guardian is checking the image", taskId: started.taskId, callId: started.callId };
      }
      out.push({ ruleId: rule.id, versionId: v.id, outcome: row.outcome, detail: row.detail });
      await db
        .insert(brandRuleHits)
        .values({ ruleId: rule.id, versionId: v.id, campaignId: v.campaignId, source: "image", outcome: row.outcome, detail: row.detail, taskId: row.taskId, ...(row.callId !== undefined ? { callId: row.callId } : {}) })
        .onConflictDoUpdate({
          target: [brandRuleHits.ruleId, brandRuleHits.versionId, brandRuleHits.source],
          set: { outcome: row.outcome, detail: row.detail, taskId: row.taskId, ...(row.callId !== undefined ? { callId: row.callId } : {}) },
        });
    }
  }
  return out;
}

/** Keep what the review found: one row per rule and version, for the 30-day count. */
export async function recordHits(db: Db, hits: { ruleId: string; versionId: string; campaignId: string; outcome: "block" | "warn"; detail: string }[]) {
  for (const h of hits) {
    await db
      .insert(brandRuleHits)
      .values({ ...h, source: "review" })
      .onConflictDoUpdate({ target: [brandRuleHits.ruleId, brandRuleHits.versionId, brandRuleHits.source], set: { outcome: h.outcome, detail: h.detail } });
  }
}

/** The verdict in Brand Guardian's words: FAIL breaks the rule, PASS keeps it; no words, or neither, is no verdict. */
export function readImageAnswer(rule: Pick<BrandRule, "onViolation">, text: string | null | undefined): Pick<ImageVerdict, "outcome" | "detail"> {
  if (!text?.trim()) return { outcome: "unchecked", detail: "the image check gave no answer" };
  if (/\bFAIL\b/i.test(text)) return { outcome: rule.onViolation, detail: text.replace(/\s+/g, " ").trim().slice(0, 200) };
  return /\bPASS\b/i.test(text) ? { outcome: "pass", detail: null } : { outcome: "unchecked", detail: "the image check gave no verdict" };
}

/** The prompt of a rule's image checks on a version: what Brand Guardian answers PASS or FAIL. */
export function imageCheckPrompt(rule: Pick<BrandRule, "title">, checks: { question: string }[], format: string): string {
  return [
    `Brand check "${rule.title}" on a ${format}. Look at the image attached as input.image_url and answer each question:`,
    ...checks.map((c, i) => `${i + 1}. ${c.question}`),
    "Answer PASS if the image keeps the rule, or FAIL and the reason if it breaks it. Answer in words only: make no image.",
  ].join("\n");
}

/** Image checks as governed calls: the brand lock and DLP steps, the route's data ceiling, then Brand Guardian's task
 * run on the hub with a short-lived link to the version's image. A language model answers; no image is generated and
 * nothing is added to the library. */
export function governedImageChecker(
  deps: ServiceDeps,
  ctx: { spaceId: string; spaceSlug: string; hubProject: string | null; login: string; memberId: string; imageUrl: (assetId: string) => Promise<string | null> },
): ImageChecker {
  return async (rule, checks, v) => {
    const imageUrl = v.assetId ? await ctx.imageUrl(v.assetId) : null;
    if (!imageUrl) return { callId: null, taskId: null, detail: "the version's image is not in the library" };
    const hub = deps.hub;
    const project = ctx.hubProject;
    const result = await governedCall(deps, {
      slot: "brand_guardian.brain",
      spaceId: ctx.spaceId,
      hubProject: project,
      campaignId: v.campaignId,
      prompt: imageCheckPrompt(rule, checks, v.format),
      level: "internal",
      // The version's image goes out as the check's input: a locked master is refused before it leaves.
      inputAssetIds: v.assetId ? [v.assetId] : [],
      login: ctx.login,
      memberId: ctx.memberId,
      ask: async (cleared, target) => {
        if (!hub || !project) return { error: "this space has no hub project" };
        try {
          const run = await startTaskRun(hub, project, ctx.spaceSlug, { task: cleared, title: `Brand Guardian: image check of "${rule.title}"`, input: { rule: rule.id, version: v.id, image_url: imageUrl, ...(target ? { model: target.model } : {}) } });
          return { handle: String(run.task_id) };
        } catch (e) {
          return { error: e instanceof HubError ? e.message : "the hub could not start Brand Guardian" };
        }
      },
    });
    if (result.status === "pending" && result.jobId) return { callId: result.callId, taskId: result.jobId, detail: null };
    return { callId: result.callId, taskId: null, detail: result.status === "blocked" ? "blocked by the DLP policy" : result.status === "refused" ? result.message : `the image check is ${result.status}` };
  };
}

/** Reads an image check's task run on the hub. */
export function hubImageReader(hub: HubCall, project: string): ImageReader {
  return async (taskId) => {
    const res = await hub(`/v1/projects/${encodeURIComponent(project)}/task-runs/${encodeURIComponent(taskId)}`, { method: "GET" });
    if (!res.ok) return res.status === 404 ? { state: "failed", error: "the task run is gone" } : { state: "running" };
    const body = (await res.json()) as { state?: string; output?: string | null };
    if (DONE.includes(body.state ?? "")) return { state: "done", text: body.output ?? null };
    if (ENDED.includes(body.state ?? "")) return { state: "failed", error: `the task run ${body.state}` };
    return { state: "running" };
  };
}

const DONE = ["done", "completed"];
const ENDED = ["failed", "cancelled", "error"];

/** A task run of the space's hub project, by Brand Guardian's profile of the space, or the project's default before
 * pnpm crew:sync made one. */
async function startTaskRun(hub: HubCall, project: string, spaceSlug: string, body: { task: string; title: string; input: Record<string, unknown> }): Promise<{ task_id: number; state: string }> {
  const run = (profile: string | null) =>
    hub(`/v1/projects/${encodeURIComponent(project)}/task-runs`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...body, ...(profile ? { profile } : {}) }),
    });
  let res = await run(handleOf(spaceSlug, ROLE_DEFAULTS.brand_guardian.slug));
  if (res.status === 404) res = await run(null);
  if (!res.ok) throw new HubError(res.status, `the hub refused Brand Guardian's task run (${res.status})`);
  return (await res.json()) as { task_id: number; state: string };
}

/** Start Brand Guardian's translation as a task run of the space's hub project, through the DLP inspection; its own
 * profile of the space runs it, or the project's default before pnpm crew:sync made one. */
export async function startTranslation(hub: HubCall, project: string, spaceSlug: string, rule: { id: string; text: string }, attached: { id: string; name: string }[]): Promise<RuleTranslationRun> {
  const out = await dispatchInspected(hub, project, translationPrompt(rule.text, attached), (cleared) =>
    startTaskRun(hub, project, spaceSlug, { task: cleared, title: "Brand Guardian: translate a brand rule", input: { rule: rule.id, assets: attached.length } }),
  );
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
