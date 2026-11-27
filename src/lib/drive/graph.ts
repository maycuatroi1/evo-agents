import { and, asc, eq, isNotNull } from "drizzle-orm";
import type { Db } from "../../db/client";
import { driveFiles, driveFolders } from "../../db/schema";
import { campaignSlug, spaceSlug, type SpaceRow } from "../kg/creative";
import { slugOf, type CreativeDoc } from "../kg/typed";
import type { DriveProvider } from "./model";

// The files an import copied, as Artifact documents of the enterprise graph: each one in its brand space, and of the
// campaign its folder belongs to, under the space's audience like everything else of the space. A document names the
// file and where it came from, never its content.

export interface ImportedRow {
  id: string;
  name: string;
  path: string | null;
  source: string;
  campaignId: string | null;
}

export const driveFileSlug = (id: string) => slugOf("drive", id);

const LABEL: Record<DriveProvider, string> = { sharepoint: "SharePoint", gdrive: "Google Drive", s3: "S3" };

export function importedDocs(space: SpaceRow, rows: readonly ImportedRow[]): CreativeDoc[] {
  if (!space.chatId) return [];
  const home = spaceSlug(space.slug);
  return rows.map((r) => ({
    slug: driveFileSlug(r.id),
    kind: "Artifact" as const,
    title: r.name,
    text: `Read-only copy from ${LABEL[r.source as DriveProvider] ?? r.source}${r.path ? `: ${r.path.slice(0, 300)}` : ""}.`,
    links: r.campaignId ? { in_space: [home], artifact_of: [campaignSlug(r.campaignId)] } : { in_space: [home] },
    level: "internal" as const,
    audience: [`chat:${space.chatId}`],
    spaceId: space.id,
    entityId: r.id,
  }));
}

/** The imported files of a space, with the campaign of their folder. */
export async function importedRows(db: Db, spaceId: string): Promise<ImportedRow[]> {
  return db
    .select({ id: driveFiles.id, name: driveFiles.name, path: driveFiles.externalPath, source: driveFiles.source, campaignId: driveFolders.campaignId })
    .from(driveFiles)
    .innerJoin(driveFolders, eq(driveFolders.id, driveFiles.folderId))
    .where(and(eq(driveFiles.spaceId, spaceId), isNotNull(driveFiles.importId)))
    .orderBy(asc(driveFiles.createdAt));
}
