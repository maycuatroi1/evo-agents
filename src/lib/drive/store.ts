import { randomUUID } from "node:crypto";
import { and, asc, desc, eq, inArray, isNotNull, isNull, lt, or, sql } from "drizzle-orm";
import type { Db } from "@/db/client";
import { assets, campaigns, driveFiles, driveFileVersions, driveFolders, driveImports, members, spaces } from "@/db/schema";
import type { Http } from "../connectors/adapters/types";
import { vaultOf, type Vault, type VaultOf } from "../connectors/vault";
import { objectKey, putStream, type BucketOf } from "../dam/s3";
import type { EachOrg } from "../tenant/each";
import { madeAssetFields } from "../assets/store";
import { extractAssetText } from "../docs/store";
import { MAX_IMPORT_FILE, MAX_IMPORT_FILES, planImport, type DriveProvider, type DriveScope } from "./model";
import { SignInError, sourceFor, type Source } from "./sources";

// The Drive of a brand space: folders, of the space or of one of its campaigns; files whose every save is a version
// pointing at an asset, so the bytes go through the media bucket like any asset; and imports that copy a company
// drive's files in, read only. A restore makes a new version, nothing is overwritten or deleted.

/** The id the vault seals an import's credential under: a box copied onto another import does not open. */
export const vaultId = (importId: string) => `drive-import:${importId}`;

export interface FolderRow {
  id: string;
  name: string;
  parentId: string | null;
  campaignId: string | null;
  campaign: string | null;
  importId: string | null;
  files: number;
}

/** The space's folders with their file counts, the campaigns a folder may belong to, and the bytes the space holds. */
export async function driveTree(db: Db, spaceId: string) {
  const folders = await db
    .select({
      id: driveFolders.id,
      name: driveFolders.name,
      parentId: driveFolders.parentId,
      campaignId: driveFolders.campaignId,
      campaign: campaigns.title,
      importId: driveFolders.importId,
      files: sql<number>`(select count(*)::int from drive_files f where f.folder_id = ${driveFolders.id})`,
    })
    .from(driveFolders)
    .leftJoin(campaigns, eq(campaigns.id, driveFolders.campaignId))
    .where(eq(driveFolders.spaceId, spaceId))
    .orderBy(asc(driveFolders.name));
  const camps = await db.select({ id: campaigns.id, title: campaigns.title }).from(campaigns).where(eq(campaigns.spaceId, spaceId)).orderBy(asc(campaigns.title));
  const [used] = await db
    .select({ bytes: sql<number>`coalesce(sum(${assets.size}), 0)::float8` })
    .from(assets)
    .where(and(eq(assets.spaceId, spaceId), eq(assets.status, "ready")));
  return { folders: folders as FolderRow[], campaigns: camps, usedBytes: Number(used?.bytes ?? 0) };
}

type Fail = { error: string; status: number };

/** A folder of the space; a subfolder keeps its parent's campaign, and nothing is made inside an import's folder. */
export async function createFolder(
  db: Db,
  f: { spaceId: string; parentId: string | null; campaignId: string | null; name: string; login: string },
): Promise<{ id: string } | Fail> {
  let campaignId = f.campaignId;
  if (f.parentId) {
    const [parent] = await db.select().from(driveFolders).where(and(eq(driveFolders.id, f.parentId), eq(driveFolders.spaceId, f.spaceId)));
    if (!parent) return { error: "no such folder in this space", status: 404 };
    if (parent.importId) return { error: "an imported folder is read-only", status: 409 };
    campaignId = parent.campaignId;
  } else if (campaignId) {
    const [c] = await db.select({ id: campaigns.id }).from(campaigns).where(and(eq(campaigns.id, campaignId), eq(campaigns.spaceId, f.spaceId)));
    if (!c) return { error: "no such campaign in this space", status: 404 };
  }
  const [row] = await db
    .insert(driveFolders)
    .values({ spaceId: f.spaceId, parentId: f.parentId, campaignId, name: f.name, createdBy: f.login })
    .onConflictDoNothing()
    .returning({ id: driveFolders.id });
  return row ?? { error: "a folder of that name is already there", status: 409 };
}

/** The folder a new campaign gets in its space's Drive; the one it already has when called again. */
export async function ensureCampaignFolder(db: Db, f: { spaceId: string; campaignId: string; title: string; login: string }): Promise<{ id: string }> {
  const [have] = await db
    .select({ id: driveFolders.id })
    .from(driveFolders)
    .where(and(eq(driveFolders.spaceId, f.spaceId), eq(driveFolders.campaignId, f.campaignId), isNull(driveFolders.parentId)));
  if (have) return have;
  const name = f.title.replace(/\s+/g, " ").trim().slice(0, 120) || "Campaign";
  for (const candidate of [name, `${name.slice(0, 100)} (${f.campaignId.slice(0, 8)})`]) {
    const [row] = await db
      .insert(driveFolders)
      .values({ spaceId: f.spaceId, parentId: null, campaignId: f.campaignId, name: candidate, createdBy: f.login })
      .onConflictDoNothing()
      .returning({ id: driveFolders.id });
    if (row) return row;
  }
  throw new Error("the campaign's Drive folder could not be made");
}

export interface FileRow {
  id: string;
  name: string;
  source: string;
  readOnly: boolean;
  currentVersion: number;
  versions: number;
  externalPath: string | null;
  updatedAt: string;
  assetId: string;
  contentType: string;
  size: number | null;
}

const fileCols = {
  id: driveFiles.id,
  name: driveFiles.name,
  source: driveFiles.source,
  readOnly: driveFiles.readOnly,
  currentVersion: driveFiles.currentVersion,
  externalPath: driveFiles.externalPath,
  updatedAt: driveFiles.updatedAt,
  assetId: driveFileVersions.assetId,
  contentType: assets.contentType,
  size: assets.size,
  versions: sql<number>`(select count(*)::int from drive_file_versions v where v.file_id = ${driveFiles.id})`,
};

const asFile = (r: Omit<FileRow, "updatedAt"> & { updatedAt: Date }): FileRow => ({ ...r, updatedAt: r.updatedAt.toISOString() });

/** The files of one folder of the space, newest first, each with its current version's asset. */
export async function filesIn(db: Db, spaceId: string, folderId: string): Promise<FileRow[]> {
  const rows = await db
    .select(fileCols)
    .from(driveFiles)
    .innerJoin(driveFileVersions, and(eq(driveFileVersions.fileId, driveFiles.id), eq(driveFileVersions.version, driveFiles.currentVersion)))
    .innerJoin(assets, eq(assets.id, driveFileVersions.assetId))
    .where(and(eq(driveFiles.spaceId, spaceId), eq(driveFiles.folderId, folderId)))
    .orderBy(desc(driveFiles.updatedAt))
    .limit(1000);
  return rows.map(asFile);
}

export interface VersionRow {
  version: number;
  assetId: string;
  size: number | null;
  contentType: string;
  note: string | null;
  restoredFrom: number | null;
  by: string | null;
  createdAt: string;
}

/** One file of the space with every version, newest first. */
export async function fileDetail(db: Db, spaceId: string, fileId: string): Promise<{ file: FileRow & { folderId: string }; versions: VersionRow[] } | null> {
  if (!/^[0-9a-f-]{36}$/.test(fileId)) return null;
  const [file] = await db
    .select({ ...fileCols, folderId: driveFiles.folderId })
    .from(driveFiles)
    .innerJoin(driveFileVersions, and(eq(driveFileVersions.fileId, driveFiles.id), eq(driveFileVersions.version, driveFiles.currentVersion)))
    .innerJoin(assets, eq(assets.id, driveFileVersions.assetId))
    .where(and(eq(driveFiles.id, fileId), eq(driveFiles.spaceId, spaceId)));
  if (!file) return null;
  const versions = await db
    .select({
      version: driveFileVersions.version,
      assetId: driveFileVersions.assetId,
      size: assets.size,
      contentType: assets.contentType,
      note: driveFileVersions.note,
      restoredFrom: driveFileVersions.restoredFrom,
      by: members.displayName,
      createdAt: driveFileVersions.createdAt,
    })
    .from(driveFileVersions)
    .innerJoin(assets, eq(assets.id, driveFileVersions.assetId))
    .leftJoin(members, eq(members.id, driveFileVersions.createdBy))
    .where(eq(driveFileVersions.fileId, fileId))
    .orderBy(desc(driveFileVersions.version));
  return { file: { ...asFile(file), folderId: file.folderId }, versions: versions.map((v) => ({ ...v, createdAt: v.createdAt.toISOString() })) };
}

async function readyAsset(db: Db, spaceId: string, assetId: string) {
  const [a] = await db
    .select({ id: assets.id, name: assets.name, origin: assets.origin })
    .from(assets)
    .where(and(eq(assets.id, assetId), eq(assets.spaceId, spaceId), eq(assets.status, "ready")));
  return a ?? null;
}

/** A new file in a folder of the space, its first version the uploaded asset. */
export async function addFile(
  db: Db,
  f: { spaceId: string; folderId: string; assetId: string; memberId: string; name?: string; note?: string | null },
): Promise<{ id: string } | Fail> {
  const [folder] = await db.select().from(driveFolders).where(and(eq(driveFolders.id, f.folderId), eq(driveFolders.spaceId, f.spaceId)));
  if (!folder) return { error: "no such folder in this space", status: 404 };
  if (folder.importId) return { error: "an imported folder is read-only", status: 409 };
  const asset = await readyAsset(db, f.spaceId, f.assetId);
  if (!asset) return { error: "no such asset in this space", status: 404 };
  return db.transaction(async (tx) => {
    const [file] = await tx
      .insert(driveFiles)
      // A new file is a draft: the agents read it once the Creative Director approves it.
      .values({ spaceId: f.spaceId, folderId: folder.id, name: f.name ?? asset.name, source: asset.origin === "generated" ? "generated" : "upload", status: "draft", createdBy: f.memberId })
      .returning({ id: driveFiles.id });
    await tx.insert(driveFileVersions).values({ fileId: file!.id, version: 1, assetId: asset.id, note: f.note ?? null, createdBy: f.memberId });
    return { id: file!.id };
  });
}

/** Add a version to a file, under a lock on the file so two saves never take the same number. */
async function pushVersion(
  db: Db,
  f: { spaceId: string; fileId: string; assetId: string; memberId: string | null; note: string | null; restoredFrom: number | null; allowReadOnly?: boolean; externalTag?: string },
): Promise<{ version: number } | Fail> {
  return db.transaction(async (tx) => {
    const [file] = await tx
      .select({ id: driveFiles.id, readOnly: driveFiles.readOnly, current: driveFiles.currentVersion })
      .from(driveFiles)
      .where(and(eq(driveFiles.id, f.fileId), eq(driveFiles.spaceId, f.spaceId)))
      .for("update");
    if (!file) return { error: "no such file in this space", status: 404 };
    if (file.readOnly && !f.allowReadOnly) return { error: "an imported file is read-only: its source changes it", status: 409 };
    const [{ max } = { max: 0 }] = await tx.select({ max: sql<number>`coalesce(max(${driveFileVersions.version}), 0)::int` }).from(driveFileVersions).where(eq(driveFileVersions.fileId, file.id));
    const version = max + 1;
    await tx.insert(driveFileVersions).values({ fileId: file.id, version, assetId: f.assetId, note: f.note, restoredFrom: f.restoredFrom, createdBy: f.memberId });
    await tx
      .update(driveFiles)
      // A new version is a draft; the agents keep reading the approved one until it is approved.
      .set({ currentVersion: version, status: "draft", updatedAt: new Date(), ...(f.externalTag !== undefined ? { externalTag: f.externalTag } : {}) })
      .where(eq(driveFiles.id, file.id));
    return { version };
  });
}

/** A new version of a file from an uploaded asset. */
export async function addVersion(db: Db, f: { spaceId: string; fileId: string; assetId: string; memberId: string; note?: string | null }): Promise<{ version: number } | Fail> {
  if (!(await readyAsset(db, f.spaceId, f.assetId))) return { error: "no such asset in this space", status: 404 };
  return pushVersion(db, { ...f, note: f.note ?? null, restoredFrom: null });
}

/** Restoring an older version makes it the newest one again, as a new version: the history stays whole. */
export async function restoreVersion(db: Db, f: { spaceId: string; fileId: string; version: number; memberId: string }): Promise<{ version: number } | Fail> {
  const [old] = await db
    .select({ assetId: driveFileVersions.assetId, current: driveFiles.currentVersion })
    .from(driveFileVersions)
    .innerJoin(driveFiles, eq(driveFiles.id, driveFileVersions.fileId))
    .where(and(eq(driveFileVersions.fileId, f.fileId), eq(driveFileVersions.version, f.version), eq(driveFiles.spaceId, f.spaceId)));
  if (!old) return { error: "no such version", status: 404 };
  if (old.current === f.version) return { error: "this is already the current version", status: 409 };
  return pushVersion(db, { spaceId: f.spaceId, fileId: f.fileId, assetId: old.assetId, memberId: f.memberId, note: null, restoredFrom: f.version });
}

// Imports.

export interface ImportRow {
  id: string;
  provider: DriveProvider;
  name: string;
  scope: DriveScope;
  status: "connected" | "needs_sign_in" | "error";
  everyHours: number;
  lastSyncAt: string | null;
  lastError: string | null;
  items: number;
  folderId: string | null;
  createdBy: string;
}

/** The space's imports as the board shows them: never the credential. */
export async function listImports(db: Db, spaceId: string): Promise<ImportRow[]> {
  const rows = await db
    .select({
      id: driveImports.id,
      provider: driveImports.provider,
      name: driveImports.name,
      scope: driveImports.scope,
      status: driveImports.status,
      everyHours: driveImports.everyHours,
      lastSyncAt: driveImports.lastSyncAt,
      lastError: driveImports.lastError,
      items: driveImports.items,
      createdBy: driveImports.createdBy,
      folderId: driveFolders.id,
    })
    .from(driveImports)
    .leftJoin(driveFolders, eq(driveFolders.importId, driveImports.id))
    .where(eq(driveImports.spaceId, spaceId))
    .orderBy(asc(driveImports.createdAt));
  return rows.map((r) => ({ ...r, lastSyncAt: r.lastSyncAt ? r.lastSyncAt.toISOString() : null }));
}

/** A new import of the space with its read-only folder; the credential is sealed before it is stored. */
export async function createImport(
  db: Db,
  vault: Vault,
  f: { spaceId: string; provider: DriveProvider; name: string; scope: DriveScope; credential: Record<string, string>; everyHours: number; login: string },
): Promise<{ id: string; folderId: string } | Fail> {
  if (!vault.ready) return { error: "this organization has no key yet: no credential can be stored", status: 503 };
  const id = randomUUID();
  const credential = vault.seal(vaultId(id), f.credential);
  return db.transaction(async (tx) => {
    await tx.insert(driveImports).values({ id, spaceId: f.spaceId, provider: f.provider, name: f.name, scope: f.scope, credential, everyHours: f.everyHours, createdBy: f.login });
    // The folder takes the import's name; a name already used gets the source after it.
    for (const name of [f.name, `${f.name} (${f.provider})`, `${f.name} (${id.slice(0, 8)})`]) {
      const [folder] = await tx.insert(driveFolders).values({ spaceId: f.spaceId, name, importId: id, createdBy: f.login }).onConflictDoNothing().returning({ id: driveFolders.id });
      if (folder) return { id, folderId: folder.id };
    }
    throw new Error("no folder name is free for the import");
  });
}

/** Replace an import's credential after its source refused the old one. */
export async function resealImport(db: Db, vault: Vault, spaceId: string, id: string, credential: Record<string, string>): Promise<boolean> {
  if (!vault.ready) return false;
  const out = await db
    .update(driveImports)
    .set({ credential: vault.seal(vaultId(id), credential), status: "connected", lastError: null })
    .where(and(eq(driveImports.id, id), eq(driveImports.spaceId, spaceId)))
    .returning({ id: driveImports.id });
  return out.length > 0;
}

export interface ImportRun {
  added: number;
  updated: number;
  unchanged: number;
  /** Files gone from the source this pass: marked removed, kept here. */
  removed: number;
  skipped: { path: string; reason: string }[];
  failed: { path: string; reason: string }[];
  status: ImportRow["status"];
  error: string | null;
}

export interface ImportDeps {
  bucket: BucketOf;
  /** The organization's vault, or where a worker gets the one of the organization it runs for. */
  vault: VaultOf;
  http?: Http;
  /** The source to read; the real one unless a test gives its own. */
  source?: (scope: DriveScope, credential: Record<string, string>) => Source;
  now?: () => Date;
}

/** One pass of an import: list the source, copy what is new or changed into the bucket as assets, each a version of
 * its read-only file, and keep what was copied for the next pass. Only reads in the source. */
export async function runImport(db: Db, deps: ImportDeps, spaceId: string, importId: string, memberId: string): Promise<ImportRun | Fail> {
  const [imp] = await db.select().from(driveImports).where(and(eq(driveImports.id, importId), eq(driveImports.spaceId, spaceId)));
  if (!imp) return { error: "no such import in this space", status: 404 };
  // One pass at a time per import; a pass left by a crashed process holds it for an hour at most.
  const [claimed] = await db
    .update(driveImports)
    .set({ runningSince: sql`now()` })
    .where(and(eq(driveImports.id, imp.id), or(isNull(driveImports.runningSince), lt(driveImports.runningSince, sql`now() - interval '1 hour'`))))
    .returning({ id: driveImports.id });
  if (!claimed) return { error: "this import is already running", status: 409 };
  try {
    return await runClaimed(db, deps, imp, spaceId, memberId);
  } finally {
    await db.update(driveImports).set({ runningSince: null }).where(eq(driveImports.id, imp.id));
  }
}

async function runClaimed(db: Db, deps: ImportDeps, imp: typeof driveImports.$inferSelect, spaceId: string, memberId: string): Promise<ImportRun> {
  const [folder] = await db.select({ id: driveFolders.id }).from(driveFolders).where(eq(driveFolders.importId, imp.id));
  const now = deps.now ?? (() => new Date());
  const run: ImportRun = { added: 0, updated: 0, unchanged: 0, removed: 0, skipped: [], failed: [], status: "connected", error: null };
  const end = async () => {
    const [{ n } = { n: 0 }] = await db.select({ n: sql<number>`count(*)::int` }).from(driveFiles).where(eq(driveFiles.importId, imp.id));
    await db.update(driveImports).set({ status: run.status, lastError: run.error, lastSyncAt: now(), items: n }).where(eq(driveImports.id, imp.id));
    return run;
  };
  if (!folder) {
    run.status = "error";
    run.error = "the import's folder is gone";
    return end();
  }
  if (!imp.credential) {
    run.status = "needs_sign_in";
    run.error = "no credential is stored";
    return end();
  }
  let credential: Record<string, string>;
  try {
    credential = (await vaultOf(deps.vault)).open(vaultId(imp.id), imp.credential);
  } catch {
    run.status = "needs_sign_in";
    run.error = "the stored credential does not open";
    return end();
  }
  const source = (deps.source ?? ((s, c) => sourceFor(s, c, deps.http ?? fetch)))(imp.scope, credential);
  try {
    const max = MAX_IMPORT_FILES * 10;
    const listed = await source.list(max);
    const known = await db
      .select({ id: driveFiles.id, externalId: driveFiles.externalId, externalTag: driveFiles.externalTag, removedAt: driveFiles.removedAt })
      .from(driveFiles)
      .where(and(eq(driveFiles.importId, imp.id), isNotNull(driveFiles.externalId)));
    const plan = planImport(
      listed,
      known.map((k) => ({ externalId: k.externalId!, externalTag: k.externalTag })),
      MAX_IMPORT_FILES,
      listed.length < max,
    );
    run.unchanged = plan.unchanged;
    // A file deleted at its source is marked removed: it stays here, and leaves the agents' prompts. One back in the
    // source is no longer removed.
    const gone = known.filter((k) => plan.removed.includes(k.externalId!) && !k.removedAt).map((k) => k.id);
    if (gone.length) await db.update(driveFiles).set({ removedAt: now(), updatedAt: now() }).where(inArray(driveFiles.id, gone));
    run.removed = gone.length;
    const listedIds = new Set(listed.map((i) => i.id));
    const back = known.filter((k) => k.removedAt && listedIds.has(k.externalId!)).map((k) => k.id);
    if (back.length) await db.update(driveFiles).set({ removedAt: null, updatedAt: now() }).where(inArray(driveFiles.id, back));
    // A file copied in gets the space's default usage rights, when it has some.
    const [space] = await db.select({ rights: spaces.defaultRights }).from(spaces).where(eq(spaces.id, spaceId));
    run.skipped = plan.skipped.map((s) => ({ path: s.item.path, reason: s.reason }));
    const fileOf = new Map(known.map((k) => [k.externalId!, k.id]));
    for (const item of [...plan.add, ...plan.update]) {
      const assetId = randomUUID();
      const key = objectKey(spaceId, assetId, item.name);
      try {
        const got = await source.read(item);
        await db.insert(assets).values({
          id: assetId,
          spaceId,
          objectKey: key,
          name: item.name,
          contentType: got.contentType,
          status: "uploading",
          createdBy: memberId,
          ...madeAssetFields("import", space?.rights ?? null, { source: { provider: imp.provider, path: item.path } }),
        });
        const size = await putStream(await deps.bucket(), key, got.contentType, got.body, MAX_IMPORT_FILE);
        await db.update(assets).set({ status: "ready", size }).where(eq(assets.id, assetId));
        // The text of a document, for the space's knowledge; a file whose text cannot be read is still copied.
        await extractAssetText(db, await deps.bucket(), assetId).catch(() => undefined);
        const fileId = fileOf.get(item.id);
        if (fileId) {
          const out = await pushVersion(db, { spaceId, fileId, assetId, memberId, note: "changed in the source", restoredFrom: null, allowReadOnly: true, externalTag: item.tag });
          if ("error" in out) throw new Error(out.error);
          run.updated++;
        } else {
          await db.transaction(async (tx) => {
            const [file] = await tx
              .insert(driveFiles)
              .values({ spaceId, folderId: folder.id, name: item.name, source: imp.provider, importId: imp.id, externalId: item.id, externalTag: item.tag, externalPath: item.path, readOnly: true, status: "draft", createdBy: memberId })
              .returning({ id: driveFiles.id });
            await tx.insert(driveFileVersions).values({ fileId: file!.id, version: 1, assetId, note: null, createdBy: memberId });
          });
          run.added++;
        }
      } catch (e) {
        await db.update(assets).set({ status: "aborted" }).where(and(eq(assets.id, assetId), eq(assets.status, "uploading")));
        if (e instanceof SignInError) throw e;
        run.failed.push({ path: item.path, reason: e instanceof Error ? e.message.slice(0, 160) : "the copy failed" });
      }
    }
    if (run.failed.length) {
      run.status = "error";
      run.error = `${run.failed.length} file(s) could not be copied`;
    }
  } catch (e) {
    run.status = e instanceof SignInError ? "needs_sign_in" : "error";
    run.error = e instanceof Error ? e.message.slice(0, 200) : "the import failed";
  }
  return end();
}

/** The imports due by their schedule, one claimed at a time so two replicas never run the same import. */
export async function claimDueImport(db: Db): Promise<{ id: string; spaceId: string; createdBy: string } | null> {
  const rows = await db.execute(sql`
    update drive_imports set last_sync_at = now()
    where id = (
      select id from drive_imports
      where status <> 'needs_sign_in' and credential is not null
        and (running_since is null or running_since < now() - interval '1 hour')
        and (last_sync_at is null or last_sync_at < now() - make_interval(hours => every_hours))
      order by last_sync_at nulls first
      limit 1
      for update skip locked
    )
    returning id, space_id, created_by`);
  const r = rows.rows[0] as { id: string; space_id: string; created_by: string } | undefined;
  return r ? { id: r.id, spaceId: r.space_id, createdBy: r.created_by } : null;
}

/** The member an import runs as in the background: the one who created it, while still active. */
export async function importRunner(db: Db, login: string): Promise<string | null> {
  const [m] = await db.select({ id: members.id }).from(members).where(and(eq(members.hubLogin, login), sql`${members.status} <> 'deactivated'`));
  return m?.id ?? null;
}

/** Remove an import. The files it copied stay, read only, in a folder that no longer syncs. */
export async function removeImport(db: Db, spaceId: string, id: string): Promise<boolean> {
  const out = await db.delete(driveImports).where(and(eq(driveImports.id, id), eq(driveImports.spaceId, spaceId))).returning({ id: driveImports.id });
  return out.length > 0;
}

const g = globalThis as unknown as { __wsDriveImports?: ReturnType<typeof setInterval> };

/** Run the imports due by their schedule, one at a time, as the member who created each. The graph takes the copied
 * files at the space's next graph sync; "Sync now" indexes them at once with the person's session. */
export function startImportWorker(db: () => Db, deps: Omit<ImportDeps, "now">, each: EachOrg, everyMs = 10 * 60_000): void {
  if (g.__wsDriveImports) return;
  let busy = false;
  g.__wsDriveImports = setInterval(() => {
    if (busy) return;
    busy = true;
    each(async () => {
      const d = db();
      for (let i = 0; i < 5; i++) {
        const due = await claimDueImport(d);
        if (!due) return;
        const runner = await importRunner(d, due.createdBy);
        if (runner) await runImport(d, deps, due.spaceId, due.id, runner);
        else await d.update(driveImports).set({ status: "error", lastError: "the member who set up the import is no longer active" }).where(eq(driveImports.id, due.id));
      }
    })
      .catch(() => undefined)
      .finally(() => {
        busy = false;
      });
  }, everyMs);
  g.__wsDriveImports.unref?.();
}
