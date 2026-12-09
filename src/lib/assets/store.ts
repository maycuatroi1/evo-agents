import { and, desc, eq, inArray, or, sql } from "drizzle-orm";
import type { Db } from "@/db/client";
import { assetCollectionItems, assetCollections, assets, campaigns, deliverableVersions, members, reviewHistory, spaces } from "@/db/schema";
import { audit } from "../access/store";
import { lockedAssetsOf } from "../rules/store";
import { assetUse, releaseGap, type AssetOrigin, type Consent, type BulkAction, type CatalogAsset, type Provenance, type Rights, type UseOf } from "./rights";

// The assets of a brand space with their usage rights, tags, collections and provenance. Reads go through the
// space's guard in the routes; every write of rights is audited under "assets".

const rightsOfRow = (r: { licence: string | null; rightsExpiresAt: Date | null; channels: string[]; regions: string[] }): Rights => ({
  licence: r.licence,
  expiresAt: r.rightsExpiresAt,
  channels: r.channels,
  regions: r.regions,
});

/** The assets among `ids` that may not be used: their rights ran out, or do not cover `use`'s channel or region, or
 * none are set and the space blocks unlicensed assets. They enter no flow, no new version and no brand lock. An id of
 * another space is not listed here: the caller's own check of the space refuses it. */
export async function unusableAssets(
  db: Db,
  spaceId: string,
  ids: readonly string[],
  now = new Date(),
  use: Pick<UseOf, "channel" | "region"> = {},
): Promise<{ id: string; name: string; reason: string; code: string }[]> {
  const unique = [...new Set(ids)].filter((id) => /^[0-9a-f-]{36}$/.test(id));
  if (!unique.length) return [];
  const [space] = await db.select({ policy: spaces.unlicensedPolicy }).from(spaces).where(eq(spaces.id, spaceId));
  const rows = await db
    .select({ id: assets.id, name: assets.name, licence: assets.licence, rightsExpiresAt: assets.rightsExpiresAt, channels: assets.channels, regions: assets.regions })
    .from(assets)
    .where(and(inArray(assets.id, unique), eq(assets.spaceId, spaceId)));
  return rows.flatMap((r) => {
    const v = assetUse(r.name, rightsOfRow(r), { ...use, unlicensed: space?.policy ?? "warn" }, now);
    return v.ok ? [] : [{ id: r.id, name: r.name, reason: v.reason, code: v.code }];
  });
}

/** The assets among `ids` that show people and have no model release: they enter no new version. */
export async function releaseGaps(db: Db, spaceId: string, ids: readonly string[]): Promise<{ id: string; name: string; reason: string }[]> {
  const unique = [...new Set(ids)].filter((id) => /^[0-9a-f-]{36}$/.test(id));
  if (!unique.length) return [];
  const rows = await db
    .select({ id: assets.id, name: assets.name, showsPeople: assets.showsPeople, modelRelease: assets.modelRelease })
    .from(assets)
    .where(and(inArray(assets.id, unique), eq(assets.spaceId, spaceId)));
  return rows.flatMap((r) => {
    const reason = releaseGap(r.name, r);
    return reason ? [{ id: r.id, name: r.name, reason }] : [];
  });
}

/** Record whether an image shows people and the release that covers them; audited under "assets". */
export async function setConsent(db: Db, spaceId: string, id: string, consent: Consent, actor: { login: string; name: string }): Promise<boolean> {
  return db.transaction(async (tx) => {
    const [row] = await tx
      .update(assets)
      .set({ showsPeople: consent.showsPeople, modelRelease: consent.modelRelease })
      .where(and(eq(assets.id, id), eq(assets.spaceId, spaceId)))
      .returning({ id: assets.id, name: assets.name });
    if (!row) return false;
    await audit(tx, {
      actor,
      category: "assets",
      action: consent.showsPeople ? (consent.modelRelease ? "release.set" : "release.missing") : "release.not_needed",
      target: row.name,
      result: consent.showsPeople && !consent.modelRelease ? "warn" : "ok",
      detail: { spaceId, assetId: id, showsPeople: consent.showsPeople, modelRelease: consent.modelRelease },
    });
    return true;
  });
}

export interface CollectionRow {
  id: string;
  name: string;
  count: number;
}

/** The space's ready assets as the catalog lists them, its collections with their counts, and the tags in use. */
export async function catalogOf(db: Db, spaceId: string): Promise<{ assets: CatalogAsset[]; collections: CollectionRow[]; tags: { tag: string; count: number }[] }> {
  const rows = await db
    .select({
      id: assets.id,
      name: assets.name,
      contentType: assets.contentType,
      size: assets.size,
      origin: assets.origin,
      tags: assets.tags,
      licence: assets.licence,
      rightsExpiresAt: assets.rightsExpiresAt,
      channels: assets.channels,
      regions: assets.regions,
      createdAt: assets.createdAt,
    })
    .from(assets)
    .where(and(eq(assets.spaceId, spaceId), eq(assets.status, "ready")))
    .orderBy(desc(assets.createdAt))
    .limit(5000);
  const cols = await db.select({ id: assetCollections.id, name: assetCollections.name }).from(assetCollections).where(eq(assetCollections.spaceId, spaceId)).orderBy(assetCollections.name);
  const items = cols.length
    ? await db.select({ collectionId: assetCollectionItems.collectionId, assetId: assetCollectionItems.assetId }).from(assetCollectionItems).where(inArray(assetCollectionItems.collectionId, cols.map((c) => c.id)))
    : [];
  const inCols = new Map<string, string[]>();
  for (const it of items) inCols.set(it.assetId, [...(inCols.get(it.assetId) ?? []), it.collectionId]);
  const locked = new Set((await lockedAssetsOf(db, spaceId)).map((a) => a.id));
  const list: CatalogAsset[] = rows.map((r) => ({
    id: r.id,
    name: r.name,
    contentType: r.contentType,
    size: r.size,
    origin: r.origin,
    tags: r.tags,
    collections: inCols.get(r.id) ?? [],
    createdAt: r.createdAt.toISOString(),
    locked: locked.has(r.id),
    ...rightsOfRow(r),
    expiresAt: r.rightsExpiresAt ? r.rightsExpiresAt.toISOString() : null,
  }));
  const tagCount = new Map<string, number>();
  for (const a of list) for (const t of a.tags) tagCount.set(t, (tagCount.get(t) ?? 0) + 1);
  const ready = new Set(list.map((a) => a.id));
  return {
    assets: list,
    collections: cols.map((c) => ({ ...c, count: items.filter((i) => i.collectionId === c.id && ready.has(i.assetId)).length })),
    tags: [...tagCount].map(([tag, count]) => ({ tag, count })).sort((a, b) => b.count - a.count || a.tag.localeCompare(b.tag)),
  };
}

export interface CampaignUsage {
  campaignId: string;
  title: string;
  /** Versions of the campaign that carry the asset. */
  versions: number;
  /** Of those, the ones approved: the placements. */
  placements: number;
}

export interface AssetDetail {
  asset: CatalogAsset & { rightsSetBy: string | null; rightsSetAt: string | null; provenance: Provenance | null; createdByName: string };
  /** Who approved the latest approved version that carries the asset, with the tier. */
  approver: { name: string; tier: string; at: string } | null;
  usage: CampaignUsage[];
}

/** One asset with its provenance, its approver and where it is used; null when it is not a ready asset of the space. */
export async function assetDetail(db: Db, spaceId: string, id: string): Promise<AssetDetail | null> {
  if (!/^[0-9a-f-]{36}$/.test(id)) return null;
  const [row] = await db
    .select({ a: assets, by: members.displayName })
    .from(assets)
    .innerJoin(members, eq(members.id, assets.createdBy))
    .where(and(eq(assets.id, id), eq(assets.spaceId, spaceId), eq(assets.status, "ready")))
    .limit(1);
  if (!row) return null;
  const a = row.a;
  const cols = await db.select({ id: assetCollectionItems.collectionId }).from(assetCollectionItems).where(eq(assetCollectionItems.assetId, id));
  const locked = (await lockedAssetsOf(db, spaceId)).some((l) => l.id === id);

  // The versions that carry the asset, with each one's campaign, and the approvals that name them.
  const versions = await db
    .select({ id: deliverableVersions.id, campaignId: deliverableVersions.campaignId, title: campaigns.title })
    .from(deliverableVersions)
    .innerJoin(campaigns, eq(campaigns.id, deliverableVersions.campaignId))
    .where(and(eq(deliverableVersions.assetId, id), eq(campaigns.spaceId, spaceId), eq(deliverableVersions.reverted, false)));
  const ids = versions.map((v) => v.id);
  const approvals = ids.length
    ? await db
        .select({ versionId: reviewHistory.versionId, heads: reviewHistory.heads, tier: reviewHistory.tier, at: reviewHistory.createdAt, name: members.displayName })
        .from(reviewHistory)
        .innerJoin(members, eq(members.id, reviewHistory.actorId))
        .where(
          and(
            eq(reviewHistory.decision, "approved"),
            inArray(reviewHistory.campaignId, [...new Set(versions.map((v) => v.campaignId))]),
            or(inArray(reviewHistory.versionId, ids), sql`${reviewHistory.heads} ?| array[${sql.join(ids.map((v) => sql`${v}`), sql`, `)}]::text[]`),
          ),
        )
        .orderBy(desc(reviewHistory.createdAt))
    : [];
  const approvedIds = new Set<string>();
  for (const r of approvals) for (const v of [r.versionId, ...r.heads]) if (v && ids.includes(v)) approvedIds.add(v);
  const byCampaign = new Map<string, CampaignUsage>();
  for (const v of versions) {
    const u = byCampaign.get(v.campaignId) ?? { campaignId: v.campaignId, title: v.title, versions: 0, placements: 0 };
    u.versions++;
    if (approvedIds.has(v.id)) u.placements++;
    byCampaign.set(v.campaignId, u);
  }
  const top = approvals[0];
  return {
    asset: {
      id: a.id,
      name: a.name,
      contentType: a.contentType,
      size: a.size,
      origin: a.origin,
      tags: a.tags,
      collections: cols.map((c) => c.id),
      createdAt: a.createdAt.toISOString(),
      locked,
      licence: a.licence,
      expiresAt: a.rightsExpiresAt ? a.rightsExpiresAt.toISOString() : null,
      channels: a.channels,
      regions: a.regions,
      rightsSetBy: a.rightsSetBy,
      rightsSetAt: a.rightsSetAt ? a.rightsSetAt.toISOString() : null,
      provenance: a.provenance,
      createdByName: row.by,
    },
    approver: top ? { name: top.name, tier: top.tier, at: top.at.toISOString() } : null,
    usage: [...byCampaign.values()].sort((x, y) => y.placements - x.placements || y.versions - x.versions),
  };
}

/** The ready assets of the space among `ids`. */
async function ownIds(db: Db, spaceId: string, ids: readonly string[]): Promise<string[]> {
  if (!ids.length) return [];
  const rows = await db.select({ id: assets.id }).from(assets).where(and(inArray(assets.id, [...ids]), eq(assets.spaceId, spaceId), eq(assets.status, "ready")));
  return rows.map((r) => r.id);
}

export type Actor = { login: string; name: string };

/** Apply a bulk action to the space's assets among `ids`; how many it changed. Rights changes are audited. */
export async function applyBulk(db: Db, spaceId: string, ids: readonly string[], action: BulkAction, actor: Actor, now = new Date()): Promise<{ changed: number } | { error: string }> {
  const own = await ownIds(db, spaceId, ids);
  if (!own.length) return { changed: 0 };
  if (action.kind === "tag") {
    const out = await db
      .update(assets)
      .set({ tags: sql`(${assets.tags} || ${JSON.stringify([action.tag])}::jsonb)` })
      .where(and(inArray(assets.id, own), sql`not (${assets.tags} ? ${action.tag})`))
      .returning({ id: assets.id });
    return { changed: out.length };
  }
  if (action.kind === "untag") {
    const out = await db
      .update(assets)
      .set({ tags: sql`(${assets.tags} - ${action.tag}::text)` })
      .where(and(inArray(assets.id, own), sql`${assets.tags} ? ${action.tag}`))
      .returning({ id: assets.id });
    return { changed: out.length };
  }
  if (action.kind === "collect" || action.kind === "uncollect") {
    const [col] = await db.select({ id: assetCollections.id }).from(assetCollections).where(and(eq(assetCollections.id, action.collectionId), eq(assetCollections.spaceId, spaceId)));
    if (!col) return { error: "no such collection in this space" };
    if (action.kind === "collect") {
      const out = await db
        .insert(assetCollectionItems)
        .values(own.map((assetId) => ({ collectionId: col.id, assetId })))
        .onConflictDoNothing()
        .returning({ id: assetCollectionItems.assetId });
      return { changed: out.length };
    }
    const out = await db
      .delete(assetCollectionItems)
      .where(and(eq(assetCollectionItems.collectionId, col.id), inArray(assetCollectionItems.assetId, own)))
      .returning({ id: assetCollectionItems.assetId });
    return { changed: out.length };
  }
  const r = action.rights;
  return db.transaction(async (tx) => {
    const out = await tx
      .update(assets)
      .set({ licence: r.licence, rightsExpiresAt: r.expiresAt ? new Date(r.expiresAt) : null, channels: r.channels, regions: r.regions, rightsSetBy: actor.name, rightsSetAt: now })
      .where(inArray(assets.id, own))
      .returning({ id: assets.id, name: assets.name });
    await audit(tx, {
      actor,
      category: "assets",
      action: r.licence ? "rights.set" : "rights.cleared",
      target: out.length === 1 ? out[0]!.name : `${out.length} assets`,
      result: "ok",
      detail: { spaceId, assetIds: out.map((o) => o.id), licence: r.licence, expiresAt: r.expiresAt, channels: r.channels, regions: r.regions },
    });
    return { changed: out.length };
  });
}

/** A new collection of the space, or the existing one of that name. */
export async function createCollection(db: Db, spaceId: string, name: string, login: string): Promise<CollectionRow> {
  const [made] = await db.insert(assetCollections).values({ spaceId, name, createdBy: login }).onConflictDoNothing().returning({ id: assetCollections.id, name: assetCollections.name });
  if (made) return { ...made, count: 0 };
  const [had] = await db.select({ id: assetCollections.id, name: assetCollections.name }).from(assetCollections).where(and(eq(assetCollections.spaceId, spaceId), eq(assetCollections.name, name)));
  const [{ n } = { n: 0 }] = await db.select({ n: sql<number>`count(*)::int` }).from(assetCollectionItems).where(eq(assetCollectionItems.collectionId, had!.id));
  return { ...had!, count: n };
}

/** Remove a collection; its assets stay. */
export async function deleteCollection(db: Db, spaceId: string, id: string): Promise<boolean> {
  const out = await db.delete(assetCollections).where(and(eq(assetCollections.id, id), eq(assetCollections.spaceId, spaceId))).returning({ id: assetCollections.id });
  return out.length > 0;
}

/** The fields an ingest writes on an asset a connector or an import made. */
export function madeAssetFields(origin: AssetOrigin, rights: Rights | null, provenance: Provenance | null) {
  return {
    origin,
    provenance,
    ...(rights
      ? { licence: rights.licence, rightsExpiresAt: rights.expiresAt ? new Date(rights.expiresAt) : null, channels: rights.channels, regions: rights.regions, rightsSetBy: "system", rightsSetAt: new Date() }
      : {}),
  };
}
