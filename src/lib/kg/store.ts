import { and, asc, eq, inArray, isNotNull, isNull, or } from "drizzle-orm";
import type { Db } from "../../db/client";
import {
  bannedTerms,
  assets,
  campaigns,
  creativeSteps,
  deliverableVersions,
  kgDocs,
  leadershipStandards,
  members,
  reviewHistory,
  spaceMembers,
  spaces,
} from "../../db/schema";
import type { HubCall } from "../dlp";
import { importedDocs, importedRows } from "../drive/graph";
import { ensureAudienceChat, type ChatState, type Ops } from "./audience";
import { memberDoc, spaceDocs, type MemberRow, type SpaceData, type SpaceRow } from "./creative";
import { syncDocs, type Known, type SyncResult } from "./sync";
import type { CreativeDoc } from "./typed";

// The database side of the enterprise graph: what a space holds, read into the rows src/lib/kg/creative.ts renders,
// and the kg_docs rows that remember what each document declared at its last sync.

export interface GraphSpace extends SpaceRow {
  hubProject: string | null;
}

export async function graphSpace(db: Db, slug: string): Promise<GraphSpace | null> {
  const [row] = await db
    .select({ id: spaces.id, slug: spaces.slug, name: spaces.name, chatId: spaces.hubChatId, hubProject: spaces.hubProject })
    .from(spaces)
    .where(eq(spaces.slug, slug));
  return row ?? null;
}

/** The logins of a space's members. */
export async function spaceLogins(db: Db, spaceId: string): Promise<string[]> {
  const rows = await db
    .select({ login: members.hubLogin })
    .from(spaceMembers)
    .innerJoin(members, eq(members.id, spaceMembers.memberId))
    .where(eq(spaceMembers.spaceId, spaceId))
    .orderBy(asc(members.hubLogin));
  return rows.map((r) => r.login);
}

export async function loadSpaceData(db: Db, space: SpaceRow): Promise<SpaceData> {
  const rows = await db
    .select({
      id: campaigns.id,
      title: campaigns.title,
      sop: campaigns.sop,
      status: campaigns.status,
      createdBy: members.hubLogin,
    })
    .from(campaigns)
    .innerJoin(members, eq(members.id, campaigns.createdBy))
    .where(eq(campaigns.spaceId, space.id))
    .orderBy(asc(campaigns.createdAt));
  const ids = rows.map((r) => r.id);
  const steps = ids.length
    ? await db
        .select({ campaignId: creativeSteps.campaignId, step: creativeSteps.step, payload: creativeSteps.payload })
        .from(creativeSteps)
        .where(inArray(creativeSteps.campaignId, ids))
    : [];
  const versions = ids.length
    ? await db
        .select({
          id: deliverableVersions.id,
          campaignId: deliverableVersions.campaignId,
          version: deliverableVersions.version,
          format: deliverableVersions.format,
          note: deliverableVersions.note,
          createdBy: members.hubLogin,
          reverted: deliverableVersions.reverted,
          assetId: deliverableVersions.assetId,
        })
        .from(deliverableVersions)
        .innerJoin(members, eq(members.id, deliverableVersions.createdBy))
        .where(inArray(deliverableVersions.campaignId, ids))
        .orderBy(asc(deliverableVersions.version))
    : [];
  const approvals = ids.length
    ? await db
        .select({
          id: reviewHistory.id,
          campaignId: reviewHistory.campaignId,
          round: reviewHistory.round,
          tier: reviewHistory.tier,
          decision: reviewHistory.decision,
          actor: members.hubLogin,
        })
        .from(reviewHistory)
        .innerJoin(members, eq(members.id, reviewHistory.actorId))
        .where(inArray(reviewHistory.campaignId, ids))
    : [];
  const library = await db
    .select({
      id: assets.id,
      name: assets.name,
      contentType: assets.contentType,
      origin: assets.origin,
      licence: assets.licence,
      expiresAt: assets.rightsExpiresAt,
      channels: assets.channels,
      regions: assets.regions,
    })
    .from(assets)
    .where(and(eq(assets.spaceId, space.id), eq(assets.status, "ready")))
    .orderBy(asc(assets.createdAt));
  const banned = await db
    .select({ term: bannedTerms.term, reason: bannedTerms.reason })
    .from(bannedTerms)
    .where(eq(bannedTerms.spaceId, space.id))
    .orderBy(asc(bannedTerms.term));
  const standards = await db
    .select({ code: leadershipStandards.code, label: leadershipStandards.label })
    .from(leadershipStandards)
    .where(eq(leadershipStandards.spaceId, space.id))
    .orderBy(asc(leadershipStandards.code));
  return {
    space,
    campaigns: rows.map((c) => ({
      ...c,
      steps: steps.filter((s) => s.campaignId === c.id).map((s) => ({ step: s.step, payload: s.payload })),
    })),
    versions,
    approvals,
    assets: library,
    bannedTerms: banned,
    standards,
  };
}

/** The members of a space, each with the spaces of the same hub project they are in that have a chat. */
export async function spaceMemberRows(db: Db, space: GraphSpace): Promise<MemberRow[]> {
  const logins = await spaceLogins(db, space.id);
  if (!logins.length || !space.hubProject) return [];
  const rows = await db
    .select({ login: members.hubLogin, displayName: members.displayName, space: spaces.slug })
    .from(spaceMembers)
    .innerJoin(members, eq(members.id, spaceMembers.memberId))
    .innerJoin(spaces, eq(spaces.id, spaceMembers.spaceId))
    .where(and(inArray(members.hubLogin, logins), eq(spaces.hubProject, space.hubProject), isNotNull(spaces.hubChatId)))
    .orderBy(asc(spaces.slug));
  const byLogin = new Map<string, MemberRow>();
  for (const r of rows) {
    const m = byLogin.get(r.login) ?? { login: r.login, displayName: r.displayName, spaces: [] };
    m.spaces.push(r.space);
    byLogin.set(r.login, m);
  }
  return [...byLogin.values()];
}

export async function knownDocs(db: Db, slugs: string[]): Promise<Map<string, Known>> {
  if (!slugs.length) return new Map();
  const rows = await db.select({ slug: kgDocs.slug, hash: kgDocs.hash, version: kgDocs.version }).from(kgDocs).where(inArray(kgDocs.slug, slugs));
  return new Map(rows.map((r) => [r.slug, { hash: r.hash, version: r.version }]));
}

export async function recordDoc(db: Db, doc: CreativeDoc, version: number, hash: string): Promise<void> {
  const row = {
    spaceId: doc.spaceId,
    kind: doc.kind,
    entityId: doc.entityId,
    links: doc.links as Record<string, string[]>,
    level: doc.level,
    audience: doc.audience,
    hash,
    version,
    syncedAt: new Date(),
  };
  await db.insert(kgDocs).values({ slug: doc.slug, ...row }).onConflictDoUpdate({ target: kgDocs.slug, set: row });
}

/** What the Graph screen reads of kg_docs: the documents of the given spaces and of the whole enterprise. */
export async function declaredDocs(db: Db, spaceIds: string[]) {
  const rows = await db
    .select({ slug: kgDocs.slug, spaceId: kgDocs.spaceId, kind: kgDocs.kind, entityId: kgDocs.entityId, links: kgDocs.links, level: kgDocs.level })
    .from(kgDocs)
    .where(spaceIds.length ? or(isNull(kgDocs.spaceId), inArray(kgDocs.spaceId, spaceIds)) : isNull(kgDocs.spaceId));
  return rows;
}

export type SpaceSync = SyncResult & { space: string; documents: number; skipped?: "no-chat" | "no-project" };

/** Render and write one space's documents, with its members' documents. Without a hub chat nothing is written:
 * a document with no audience would be open to the whole enterprise. */
export async function syncSpaceGraph(db: Db, hub: HubCall, space: GraphSpace): Promise<SpaceSync> {
  if (!space.hubProject) return { status: "done", outcomes: [], space: space.slug, documents: 0, skipped: "no-project" };
  if (!space.chatId) return { status: "done", outcomes: [], space: space.slug, documents: 0, skipped: "no-chat" };
  const docs = [
    ...spaceDocs(await loadSpaceData(db, space)),
    ...importedDocs(space, await importedRows(db, space.id)),
    ...(await spaceMemberRows(db, space)).map(memberDoc),
  ];
  const known = await knownDocs(db, docs.map((d) => d.slug));
  const result = await syncDocs(hub, space.hubProject, docs, known, async (doc, outcome) => {
    if (outcome.action === "written") await recordDoc(db, doc, outcome.version, outcome.hash);
  });
  if (result.status === "done") await db.update(spaces).set({ graphSyncedAt: new Date() }).where(eq(spaces.id, space.id));
  return { ...result, space: space.slug, documents: docs.length };
}

/** Write the space's imported Drive files only, right after an import copied them: the rest of the space waits for
 * its own graph sync. Nothing without a hub project or a chat, as for the whole space. */
export async function syncImportedGraph(db: Db, hub: HubCall, space: GraphSpace): Promise<SpaceSync> {
  if (!space.hubProject) return { status: "done", outcomes: [], space: space.slug, documents: 0, skipped: "no-project" };
  if (!space.chatId) return { status: "done", outcomes: [], space: space.slug, documents: 0, skipped: "no-chat" };
  const docs = importedDocs(space, await importedRows(db, space.id));
  const known = await knownDocs(db, docs.map((d) => d.slug));
  const result = await syncDocs(hub, space.hubProject, docs, known, async (doc, outcome) => {
    if (outcome.action === "written") await recordDoc(db, doc, outcome.version, outcome.hash);
  });
  return { ...result, space: space.slug, documents: docs.length };
}

/** The space's audience chat, made by the ops identity when the space has none or has one a person made, with its
 * people made equal to the space's members. A replaced chat's id is swapped on the space here, so the documents
 * written next carry the new audience. */
export async function prepareSpaceChat(db: Db, ops: Ops, space: GraphSpace): Promise<ChatState> {
  const logins = await spaceLogins(db, space.id);
  const state = await ensureAudienceChat(ops, `${space.name}: graph audience`, space.chatId, logins);
  if (state.created) {
    await db.update(spaces).set({ hubChatId: state.chatId }).where(eq(spaces.id, space.id));
    space.chatId = state.chatId;
  }
  return state;
}
