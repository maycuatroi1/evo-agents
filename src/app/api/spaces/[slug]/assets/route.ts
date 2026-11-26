import { and, desc, eq, ne } from "drizzle-orm";
import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { assets, members } from "@/db/schema";
import { guardSpaceRow } from "@/lib/guard";

// The Assets store of a space: its files, newest first, with who uploaded them. An upload that was aborted is left
// out; one still uploading is listed so its starter can see it.
export async function GET(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "viewer");
  if (!guard.ok) return guard.response;
  const rows = await db()
    .select({
      id: assets.id,
      name: assets.name,
      contentType: assets.contentType,
      size: assets.size,
      status: assets.status,
      createdAt: assets.createdAt,
      by: members.displayName,
    })
    .from(assets)
    .innerJoin(members, eq(members.id, assets.createdBy))
    .where(and(eq(assets.spaceId, guard.space.id), ne(assets.status, "aborted")))
    .orderBy(desc(assets.createdAt))
    .limit(200);
  return NextResponse.json({ assets: rows, role: guard.role });
}
