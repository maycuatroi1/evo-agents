import { eq } from "drizzle-orm";
import { atLeast, type Role } from "@/db/access";
import type { Db } from "@/db/client";
import { assets, spaces } from "@/db/schema";

/** An asset with the slug of the space it belongs to, for the role check that must come before any signing. */
export async function loadAsset(db: Db, id: string) {
  if (!/^[0-9a-f-]{36}$/.test(id)) return null;
  const rows = await db
    .select({
      id: assets.id,
      objectKey: assets.objectKey,
      uploadId: assets.uploadId,
      status: assets.status,
      name: assets.name,
      createdBy: assets.createdBy,
      space: spaces.slug,
    })
    .from(assets)
    .innerJoin(spaces, eq(spaces.id, assets.spaceId))
    .where(eq(assets.id, id))
    .limit(1);
  return rows[0] ?? null;
}

/** Parts, abort and complete belong to whoever started the upload, or to a team lead and above. */
export function canManageUpload(role: Role, createdBy: string, memberId: string | null): boolean {
  return (memberId !== null && memberId === createdBy) || atLeast(role, "team_lead");
}
