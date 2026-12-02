import { and, asc, desc, eq, gt, inArray, isNotNull, lte } from "drizzle-orm";
import type { AnyPgColumn } from "drizzle-orm/pg-core";
import type { Role } from "@/db/access";
import type { Db, Tx } from "@/db/client";
import { assets, brainDrafts, driveFiles, driveFileVersions, knowledgeDocs, knowledgeLayers, popPrompts, spaces } from "@/db/schema";
import { audit } from "../access/store";
import { brainHash, type Brain } from "../brain/document";
import { BrainChanged, loadBrain, recordSync, saveBrain } from "../brain/store";
import type { Bucket } from "../dam/s3";
import { assetText } from "../docs/store";
import type { TextStatus } from "../docs/extract";
import {
  APPROVER,
  NOTICE_DAYS,
  exclusionOf,
  knowledgeForPrompt,
  noticesOf,
  shownStatus,
  transition,
  type Exclusion,
  type KnowledgeKind,
  type KnowledgeStatus,
  type Notice,
  type PromptItem,
  type PromptKnowledge,
  type Transition,
} from "./lifecycle";
import { atLeast } from "@/db/access";

// The lifecycle of a space's knowledge in the database. The brain's live tables hold its approved version and an
// edit waits in brain_drafts; documents, Drive files and P.O.P versions carry their own status. Every review is
// written to the audit log.

type Fail = { ok: false; error: string; status: number };
type Who = { memberId: string | null; login: string; name: string; role: Role };

const fail = (error: string, status = 409): Fail => ({ ok: false, error, status });
const iso = (d: Date | null) => (d ? d.toISOString() : null);

// The brain.

export interface BrainDraft {
  brain: Brain;
  base: string;
  status: "draft" | "in_review";
  source: "workspace" | "hub";
  hubVersion: number | null;
  validFrom: string | null;
  validUntil: string | null;
  updatedAt: string;
}

export async function brainDraftOf(db: Db, spaceId: string): Promise<BrainDraft | null> {
  const [d] = await db.select().from(brainDrafts).where(eq(brainDrafts.spaceId, spaceId));
  if (!d) return null;
  return { brain: d.brain, base: d.base, status: d.status, source: d.source, hubVersion: d.hubVersion, validFrom: iso(d.validFrom), validUntil: iso(d.validUntil), updatedAt: d.updatedAt.toISOString() };
}

/** Keep an edit of the brain as its draft; the live brain, which the agents read and a sync pushes, does not change.
 * `base` is the hash of the approved brain the edit was made from: BrainChanged when it is no longer that one. A pull
 * from the hub goes straight to review. */
export async function saveBrainDraft(
  db: Db,
  space: { id: string; name: string },
  brain: Brain,
  base: string,
  by: { memberId: string | null; source?: "workspace" | "hub"; hubVersion?: number | null; validFrom?: Date | null; validUntil?: Date | null },
): Promise<void> {
  await db.transaction(async (tx) => {
    const live = brainHash(await loadBrain(tx, space));
    if (live !== base) throw new BrainChanged();
    const source = by.source ?? "workspace";
    const row = {
      brain,
      base,
      status: source === "hub" ? ("in_review" as const) : ("draft" as const),
      source,
      hubVersion: by.hubVersion ?? null,
      validFrom: by.validFrom ?? null,
      validUntil: by.validUntil ?? null,
      createdBy: by.memberId,
      updatedAt: new Date(),
    };
    await tx.insert(brainDrafts).values({ spaceId: space.id, ...row }).onConflictDoUpdate({ target: brainDrafts.spaceId, set: row });
  });
}

/** Move the brain's draft on: submit it, approve it (it becomes the live brain), send it back, or discard it. */
export async function reviewBrain(db: Db, space: { id: string; name: string }, action: Transition | "discard", who: Who): Promise<{ ok: true; status: KnowledgeStatus | "discarded" } | Fail> {
  const draft = await brainDraftOf(db, space.id);
  if (!draft) return fail("the brain has no draft", 404);
  if (action === "discard") {
    if (!atLeast(who.role, "team_lead")) return fail("a team lead or above discards a draft", 403);
    await db.delete(brainDrafts).where(eq(brainDrafts.spaceId, space.id));
    await logReview(db, who, "brain", space.id, "discard");
    return { ok: true, status: "discarded" };
  }
  const t = transition(draft.status, action, who.role);
  if (!t.ok) return fail(t.error, atLeast(who.role, APPROVER) ? 409 : 403);
  if (t.status !== "approved") {
    await db.update(brainDrafts).set({ status: t.status as "draft" | "in_review", updatedAt: new Date() }).where(eq(brainDrafts.spaceId, space.id));
    await logReview(db, who, "brain", space.id, action);
    return { ok: true, status: t.status };
  }
  const brain = { ...draft.brain, name: space.name };
  try {
    await db.transaction(async (tx) => {
      await saveBrain(tx, space.id, brain, draft.base);
      await tx
        .update(knowledgeLayers)
        .set({ status: "approved", reviewedBy: who.memberId, reviewedAt: new Date(), validFrom: draft.validFrom ? new Date(draft.validFrom) : null, validUntil: draft.validUntil ? new Date(draft.validUntil) : null })
        .where(eq(knowledgeLayers.spaceId, space.id));
      await tx.delete(brainDrafts).where(eq(brainDrafts.spaceId, space.id));
    });
  } catch (e) {
    if (!(e instanceof BrainChanged)) throw e;
    return fail("the approved brain changed after this draft was made: discard it and edit again");
  }
  // A draft pulled from the hub is the hub's version: approving it makes both sides the same.
  if (draft.source === "hub" && draft.hubVersion !== null) await recordSync(db, space.id, brainHash(brain), draft.hubVersion);
  await logReview(db, who, "brain", space.id, "approve");
  return { ok: true, status: "approved" };
}

async function logReview(db: Db, who: Who, kind: KnowledgeKind | "brain", id: string, action: string, detail: Record<string, unknown> = {}) {
  await audit(db, { actor: { login: who.login, name: who.name }, category: "assets", action: `knowledge.${action}`, target: `${kind}:${id}`, result: "ok", detail: { kind, ...detail } });
}

// Documents, Drive files, P.O.P versions and layers.

export interface KnowledgeItem {
  kind: KnowledgeKind;
  id: string;
  title: string;
  status: KnowledgeStatus;
  /** The status as shown: an approved item past its window reads expired. */
  shown: KnowledgeStatus;
  /** Why the agents do not read it now; null when they do. */
  leftOut: Exclusion | null;
  validFrom: string | null;
  validUntil: string | null;
  removedAt: string | null;
  textStatus: TextStatus | null;
  chars: number;
  reviewedAt: string | null;
}

const item = (
  kind: KnowledgeKind,
  r: { id: string; title: string; status: KnowledgeStatus; validFrom: Date | null; validUntil: Date | null; removedAt?: Date | null; reviewedAt: Date | null; textStatus?: TextStatus | null; chars?: number },
  now: Date,
): KnowledgeItem => ({
  kind,
  id: r.id,
  title: r.title,
  status: r.status,
  shown: shownStatus(r, now),
  leftOut: exclusionOf(r, now),
  validFrom: iso(r.validFrom),
  validUntil: iso(r.validUntil),
  removedAt: iso(r.removedAt ?? null),
  textStatus: r.textStatus ?? null,
  chars: r.chars ?? 0,
  reviewedAt: iso(r.reviewedAt),
});

/** Every piece of the space's knowledge with its status and whether the agents read it now. */
export async function knowledgeOf(db: Db, spaceId: string, now = new Date()): Promise<KnowledgeItem[]> {
  const layers = await db
    .select({ id: knowledgeLayers.id, layer: knowledgeLayers.layer, title: knowledgeLayers.title, status: knowledgeLayers.status, validFrom: knowledgeLayers.validFrom, validUntil: knowledgeLayers.validUntil, reviewedAt: knowledgeLayers.reviewedAt })
    .from(knowledgeLayers)
    .where(eq(knowledgeLayers.spaceId, spaceId))
    .orderBy(asc(knowledgeLayers.layer));
  const docs = await docRows(db, spaceId);
  const files = await db
    .select({ id: driveFiles.id, title: driveFiles.name, status: driveFiles.status, validFrom: driveFiles.validFrom, validUntil: driveFiles.validUntil, removedAt: driveFiles.removedAt, reviewedAt: driveFiles.reviewedAt })
    .from(driveFiles)
    .where(eq(driveFiles.spaceId, spaceId))
    .orderBy(asc(driveFiles.name));
  const pops = await db
    .select({ id: popPrompts.id, slug: popPrompts.slug, version: popPrompts.version, status: popPrompts.status, validFrom: popPrompts.validFrom, validUntil: popPrompts.validUntil, reviewedAt: popPrompts.reviewedAt })
    .from(popPrompts)
    .where(eq(popPrompts.spaceId, spaceId))
    .orderBy(asc(popPrompts.slug), desc(popPrompts.version));
  return [
    ...layers.map((l) => item("layer", { ...l, title: `Layer ${l.layer}: ${l.title}` }, now)),
    ...docs.map((d) => item("doc", { ...d, chars: d.text.length }, now)),
    ...files.map((f) => item("drive", f, now)),
    ...pops.map((p) => item("pop", { ...p, title: `${p.slug} v${p.version}` }, now)),
  ];
}

/** The space's documents, a Drive file's taking the text of its approved version and its removal. */
async function docRows(db: Db, spaceId: string) {
  const rows = await db
    .select({
      id: knowledgeDocs.id,
      title: knowledgeDocs.title,
      text: knowledgeDocs.text,
      textStatus: knowledgeDocs.textStatus,
      status: knowledgeDocs.status,
      validFrom: knowledgeDocs.validFrom,
      validUntil: knowledgeDocs.validUntil,
      removedAt: knowledgeDocs.removedAt,
      reviewedAt: knowledgeDocs.reviewedAt,
      driveFileId: knowledgeDocs.driveFileId,
      fileRemovedAt: driveFiles.removedAt,
      fileApproved: driveFiles.approvedVersion,
    })
    .from(knowledgeDocs)
    .leftJoin(driveFiles, eq(driveFiles.id, knowledgeDocs.driveFileId))
    .where(eq(knowledgeDocs.spaceId, spaceId))
    .orderBy(asc(knowledgeDocs.title));
  const approved = rows.filter((r) => r.driveFileId && r.fileApproved !== null);
  const texts = new Map<string, string>();
  if (approved.length) {
    const vs = await db
      .select({ fileId: driveFileVersions.fileId, version: driveFileVersions.version, text: assets.text })
      .from(driveFileVersions)
      .innerJoin(assets, eq(assets.id, driveFileVersions.assetId))
      .where(inArray(driveFileVersions.fileId, approved.map((r) => r.driveFileId!)));
    for (const r of approved) {
      const v = vs.find((x) => x.fileId === r.driveFileId && x.version === r.fileApproved);
      if (v?.text) texts.set(r.id, v.text);
    }
  }
  return rows.map((r) => ({
    ...r,
    // A document of a Drive file is gone with the file, and reads the file's approved version.
    removedAt: r.removedAt ?? r.fileRemovedAt ?? null,
    text: texts.get(r.id) ?? r.text,
    status: r.driveFileId && r.fileApproved === null && r.status === "approved" ? ("draft" as const) : r.status,
  }));
}

/** What the crew's prompts carry of the space's knowledge now: approved layers and documents inside their window. */
export async function promptKnowledgeOf(db: Db, spaceId: string, now = new Date()): Promise<PromptKnowledge> {
  const layers = await db
    .select({ id: knowledgeLayers.id, layer: knowledgeLayers.layer, title: knowledgeLayers.title, body: knowledgeLayers.body, status: knowledgeLayers.status, validFrom: knowledgeLayers.validFrom, validUntil: knowledgeLayers.validUntil })
    .from(knowledgeLayers)
    .where(eq(knowledgeLayers.spaceId, spaceId));
  const docs = await docRows(db, spaceId);
  const items: PromptItem[] = [
    ...layers.map((l) => ({ kind: "layer" as const, id: l.id, title: `Layer ${l.layer}: ${l.title}`, text: l.body, status: l.status, validFrom: l.validFrom, validUntil: l.validUntil })),
    ...docs.map((d) => ({ kind: "doc" as const, id: d.id, title: d.title, text: d.text, status: d.status, validFrom: d.validFrom, validUntil: d.validUntil, removedAt: d.removedAt })),
  ];
  return knowledgeForPrompt(items, now);
}

/** Attach a document to the space's knowledge, as a draft: its text from an asset, or from a Drive file's current
 * version. A scanned PDF is attached marked no_text, and carries nothing to the prompt. */
export async function attachDoc(
  db: Db,
  bucket: Bucket,
  spaceId: string,
  src: { assetId?: string; driveFileId?: string; title?: string },
  who: Who,
): Promise<{ ok: true; id: string; textStatus: TextStatus } | Fail> {
  let assetId = src.assetId ?? null;
  let title = src.title?.trim() || null;
  if (src.driveFileId) {
    const [f] = await db
      .select({ name: driveFiles.name, assetId: driveFileVersions.assetId, removedAt: driveFiles.removedAt })
      .from(driveFiles)
      .innerJoin(driveFileVersions, and(eq(driveFileVersions.fileId, driveFiles.id), eq(driveFileVersions.version, driveFiles.currentVersion)))
      .where(and(eq(driveFiles.id, src.driveFileId), eq(driveFiles.spaceId, spaceId)));
    if (!f) return fail("no such file in this space", 404);
    if (f.removedAt) return fail("this file was deleted at its source");
    assetId = f.assetId;
    title ??= f.name;
  }
  if (!assetId) return fail("name an asset or a Drive file", 400);
  const text = await assetText(db, bucket, spaceId, assetId);
  if (!text) return fail("no such asset in this space", 404);
  if (text.status === "unsupported") return fail("only a PDF, DOCX, TXT or MD file can be knowledge", 422);
  const [row] = await db
    .insert(knowledgeDocs)
    .values({ spaceId, assetId, driveFileId: src.driveFileId ?? null, title: (title ?? text.name).slice(0, 200), text: text.text, textStatus: text.status, status: "draft", createdBy: who.memberId })
    .returning({ id: knowledgeDocs.id });
  await logReview(db, who, "doc", row!.id, "attach", { textStatus: text.status });
  return { ok: true, id: row!.id, textStatus: text.status };
}

/** Edit a document's text: a new draft that replaces the approved one when it is approved. */
export async function editDoc(db: Db, spaceId: string, id: string, edit: { title?: string; text: string }, who: Who): Promise<{ ok: true; id: string } | Fail> {
  const [d] = await db.select().from(knowledgeDocs).where(and(eq(knowledgeDocs.id, id), eq(knowledgeDocs.spaceId, spaceId)));
  if (!d) return fail("no such document", 404);
  if (d.status !== "approved") {
    await db.update(knowledgeDocs).set({ text: edit.text, title: edit.title?.trim() || d.title, status: "draft", updatedAt: new Date() }).where(eq(knowledgeDocs.id, id));
    return { ok: true, id };
  }
  const [row] = await db
    .insert(knowledgeDocs)
    .values({ spaceId, assetId: d.assetId, driveFileId: d.driveFileId, title: edit.title?.trim() || d.title, text: edit.text, textStatus: edit.text.trim() ? "ok" : "no_text", status: "draft", validFrom: d.validFrom, validUntil: d.validUntil, supersedes: d.id, createdBy: who.memberId })
    .returning({ id: knowledgeDocs.id });
  await logReview(db, who, "doc", row!.id, "edit", { supersedes: d.id });
  return { ok: true, id: row!.id };
}

type Lifecycled = typeof knowledgeLayers | typeof knowledgeDocs | typeof driveFiles | typeof popPrompts;
const TABLES: Record<KnowledgeKind, Lifecycled> = { layer: knowledgeLayers, doc: knowledgeDocs, drive: driveFiles, pop: popPrompts };

/** The status of one item of the space; null when there is none. */
async function statusOf(db: Db | Tx, kind: KnowledgeKind, spaceId: string, id: string): Promise<KnowledgeStatus | null> {
  const t = TABLES[kind] as typeof knowledgeDocs;
  const [row] = await db.select({ status: t.status }).from(t).where(and(eq(t.id, id), eq(t.spaceId, spaceId)));
  return row?.status ?? null;
}

async function setOn(db: Db | Tx, kind: KnowledgeKind, id: string, values: { status?: KnowledgeStatus; validFrom?: Date | null; validUntil?: Date | null; reviewedBy?: string | null; reviewedAt?: Date }) {
  const t = TABLES[kind] as typeof knowledgeDocs;
  await db.update(t).set(values).where(eq(t.id, id));
}

/** Move one item on: submit, approve, send back or retire it, or set its window. Approving is the Creative
 * Director's, and so is a window. */
export async function reviewItem(
  db: Db,
  spaceId: string,
  kind: KnowledgeKind,
  id: string,
  action: Transition | "window",
  who: Who,
  window: { validFrom: Date | null; validUntil: Date | null } | null = null,
): Promise<{ ok: true; status: KnowledgeStatus } | Fail> {
  if (!/^[0-9a-f-]{36}$/.test(id)) return fail("no such item", 404);
  const status = await statusOf(db, kind, spaceId, id);
  if (!status) return fail("no such item", 404);
  const row = { status };
  if (action === "window") {
    if (!atLeast(who.role, APPROVER)) return fail("the Creative Director sets a validity window", 403);
    if (!window) return fail("a window needs its dates", 400);
    await setOn(db, kind, id, { validFrom: window.validFrom, validUntil: window.validUntil });
    await logReview(db, who, kind, id, "window", { validFrom: iso(window.validFrom), validUntil: iso(window.validUntil) });
    return { ok: true, status: row.status };
  }
  // A layer changes through the brain's draft; here it is only retired, or approved again after.
  if (kind === "layer" && (action === "submit" || action === "reject")) return fail("a layer is edited through the brain's draft");
  const t = kind === "layer" && action === "approve" && row.status === "expired" ? ({ ok: true, status: "approved" } as const) : transition(row.status, action, who.role);
  if (!t.ok) return fail(t.error, atLeast(who.role, APPROVER) ? 409 : 403);
  if (kind === "layer" && !atLeast(who.role, APPROVER)) return fail("the Creative Director approves knowledge", 403);
  const reviewed = t.status === "approved" || t.status === "expired" ? { reviewedBy: who.memberId, reviewedAt: new Date() } : {};
  await db.transaction(async (tx) => {
    if (kind === "drive") {
      const [f] = await tx.select({ current: driveFiles.currentVersion }).from(driveFiles).where(eq(driveFiles.id, id));
      await tx
        .update(driveFiles)
        .set({ status: t.status, ...reviewed, ...(t.status === "approved" ? { approvedVersion: f!.current } : {}) })
        .where(eq(driveFiles.id, id));
    } else {
      await setOn(tx, kind, id, { status: t.status, ...reviewed });
    }
    if (kind === "doc" && t.status === "approved") {
      // The approved edit replaces the one it was made from.
      const [d] = await tx.select({ supersedes: knowledgeDocs.supersedes }).from(knowledgeDocs).where(eq(knowledgeDocs.id, id));
      if (d?.supersedes) await tx.update(knowledgeDocs).set({ status: "expired", updatedAt: new Date() }).where(eq(knowledgeDocs.id, d.supersedes));
    }
  });
  await logReview(db, who, kind, id, action);
  return { ok: true, status: t.status };
}

// The inbox's notices.

/** Knowledge whose window, and assets whose usage rights, end within NOTICE_DAYS, in the spaces given. */
export async function noticesFor(db: Db, spaceIds: readonly string[], now = new Date()): Promise<Notice[]> {
  if (!spaceIds.length) return [];
  const until = new Date(now.getTime() + NOTICE_DAYS * 86_400_000);
  const soon = (t: { validUntil: AnyPgColumn }) => and(isNotNull(t.validUntil), gt(t.validUntil, now), lte(t.validUntil, until));
  const layers = await db
    .select({ id: knowledgeLayers.id, layer: knowledgeLayers.layer, title: knowledgeLayers.title, space: spaces.slug, until: knowledgeLayers.validUntil, status: knowledgeLayers.status })
    .from(knowledgeLayers)
    .innerJoin(spaces, eq(spaces.id, knowledgeLayers.spaceId))
    .where(and(inArray(knowledgeLayers.spaceId, [...spaceIds]), soon(knowledgeLayers)));
  const docs = await db
    .select({ id: knowledgeDocs.id, title: knowledgeDocs.title, space: spaces.slug, until: knowledgeDocs.validUntil, status: knowledgeDocs.status, removedAt: knowledgeDocs.removedAt })
    .from(knowledgeDocs)
    .innerJoin(spaces, eq(spaces.id, knowledgeDocs.spaceId))
    .where(and(inArray(knowledgeDocs.spaceId, [...spaceIds]), soon(knowledgeDocs)));
  const files = await db
    .select({ id: driveFiles.id, title: driveFiles.name, space: spaces.slug, until: driveFiles.validUntil, status: driveFiles.status, removedAt: driveFiles.removedAt })
    .from(driveFiles)
    .innerJoin(spaces, eq(spaces.id, driveFiles.spaceId))
    .where(and(inArray(driveFiles.spaceId, [...spaceIds]), soon(driveFiles)));
  const pops = await db
    .select({ id: popPrompts.id, slug: popPrompts.slug, version: popPrompts.version, space: spaces.slug, until: popPrompts.validUntil, status: popPrompts.status })
    .from(popPrompts)
    .innerJoin(spaces, eq(spaces.id, popPrompts.spaceId))
    .where(and(inArray(popPrompts.spaceId, [...spaceIds]), soon(popPrompts)));
  const rights = await db
    .select({ id: assets.id, title: assets.name, space: spaces.slug, until: assets.rightsExpiresAt })
    .from(assets)
    .innerJoin(spaces, eq(spaces.id, assets.spaceId))
    .where(and(inArray(assets.spaceId, [...spaceIds]), eq(assets.status, "ready"), isNotNull(assets.licence), isNotNull(assets.rightsExpiresAt), gt(assets.rightsExpiresAt, now), lte(assets.rightsExpiresAt, until)));
  return noticesOf(
    [
      ...layers.map((l) => ({ kind: "layer" as const, id: l.id, title: `Layer ${l.layer}: ${l.title}`, space: l.space, until: l.until, live: l.status === "approved" })),
      ...docs.map((d) => ({ kind: "doc" as const, id: d.id, title: d.title, space: d.space, until: d.until, live: d.status === "approved" && !d.removedAt })),
      ...files.map((f) => ({ kind: "drive" as const, id: f.id, title: f.title, space: f.space, until: f.until, live: f.status === "approved" && !f.removedAt })),
      ...pops.map((p) => ({ kind: "pop" as const, id: p.id, title: `${p.slug} v${p.version}`, space: p.space, until: p.until, live: p.status === "approved" })),
      ...rights.map((r) => ({ kind: "rights" as const, id: r.id, title: r.title, space: r.space, until: r.until, live: true })),
    ],
    now,
  );
}

/** A P.O.P version the crew may use now: approved and inside its window. */
export function popUsable(p: { status: KnowledgeStatus; validFrom: Date | null; validUntil: Date | null }, now = new Date()): Exclusion | null {
  return exclusionOf(p, now);
}
