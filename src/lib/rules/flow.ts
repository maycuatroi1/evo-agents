import { and, eq, inArray } from "drizzle-orm";
import type { Db } from "@/db/client";
import { brandRules, members } from "@/db/schema";
import type { HubCall } from "../dlp";
import { HubError } from "../hub";
import { brandImageChecker } from "./checker";
import { dryRun, kindOf, sandboxTranslate, type ImageVerdict, type Translation } from "./model";
import { asRule, latestVersionsOf, refreshTranslation, spaceAssets, startTranslation, type RuleRow } from "./store";

// The server side of a rule's life before it binds: Brand Guardian translates the words (a hub task run, or the
// sandbox stand-in when the space has no hub project), then the translation is dry-run on the space's latest versions
// and the rule waits as a draft for its author to send it to a Creative Director.

export interface Actor {
  login: string;
  memberId: string;
  hub: HubCall | null;
}

type SpaceRef = { id: string; slug: string; hubProject: string | null };

/** Apply a translation and dry-run it: the rule becomes a draft with its checks and what they would do. */
export async function settleTranslation(db: Db, space: SpaceRef, row: RuleRow, t: Translation, actor: Actor): Promise<RuleRow> {
  const rule = { ...asRule(row), kind: kindOf(t.subtype), subtype: t.subtype, scope: t.scope, onViolation: t.onViolation, checks: t.checks };
  const versions = await latestVersionsOf(db, space.id);
  const images: ImageVerdict[] = [];
  const image = rule.checks.find((c) => c.kind === "image");
  if (image && image.kind === "image" && versions.some((v) => v.assetId)) {
    const check = await brandImageChecker(db, { spaceId: space.id, hubProject: space.hubProject }, actor.hub, actor.login, actor.memberId);
    for (const v of versions.filter((x) => x.assetId)) images.push(await check(rule, image, v));
  }
  const [out] = await db
    .update(brandRules)
    .set({ kind: rule.kind, subtype: rule.subtype, title: t.title, scope: rule.scope, onViolation: rule.onViolation, checks: rule.checks, status: "draft", dryRun: dryRun(rule, versions, images), updatedAt: new Date() })
    .where(and(eq(brandRules.id, row.id), eq(brandRules.status, "translating")))
    .returning();
  return out ?? row;
}

/** Start the translation of a rule's words: on the hub when the space has a project, else in the sandbox at once. */
export async function translate(db: Db, space: SpaceRef, row: RuleRow, actor: Actor): Promise<RuleRow> {
  const attached = await spaceAssets(db, space.id, row.assetIds);
  if (space.hubProject && actor.hub) {
    let run;
    try {
      run = await startTranslation(actor.hub, space.hubProject, space.slug, row, attached);
    } catch (e) {
      run = { mode: "hub" as const, taskId: null, state: "failed", error: e instanceof HubError ? e.message : "the hub could not start Brand Guardian" };
    }
    const failed = !run.taskId;
    const [out] = await db
      .update(brandRules)
      .set({ translation: run, status: failed ? "failed" : "translating", updatedAt: new Date() })
      .where(eq(brandRules.id, row.id))
      .returning();
    return out ?? row;
  }
  const [mid] = await db
    .update(brandRules)
    .set({ translation: { mode: "sandbox", taskId: null, state: "done" }, updatedAt: new Date() })
    .where(eq(brandRules.id, row.id))
    .returning();
  return settleTranslation(db, space, mid ?? row, sandboxTranslate(row.text, row.assetIds), actor);
}

/** A rule still translating on the hub, read again: settled once Brand Guardian answered, failed if it ended without. */
export async function refresh(db: Db, space: SpaceRef, row: RuleRow, actor: Actor): Promise<RuleRow> {
  if (row.status !== "translating" || row.translation?.mode !== "hub" || !space.hubProject || !actor.hub) return row;
  const { run, translation } = await refreshTranslation(actor.hub, space.hubProject, row.translation);
  if (translation) return settleTranslation(db, space, { ...row, translation: run }, translation, actor);
  const [out] = await db
    .update(brandRules)
    .set({ translation: run, ...(run.error ? { status: "failed" as const } : {}), updatedAt: new Date() })
    .where(and(eq(brandRules.id, row.id), eq(brandRules.status, "translating")))
    .returning();
  return out ?? row;
}

/** The display names of the people a list of rules names. */
export async function namesOf(db: Db, ids: (string | null)[]): Promise<Record<string, string>> {
  const want = [...new Set(ids.filter((x): x is string => !!x))];
  if (want.length === 0) return {};
  const rows = await db.select({ id: members.id, name: members.displayName }).from(members).where(inArray(members.id, want));
  return Object.fromEntries(rows.map((r) => [r.id, r.name]));
}
