import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { catalogOf } from "@/lib/assets/store";
import { guardSpaceRow } from "@/lib/guard";

// The Assets board of a space: every ready asset with its rights, tags and collections. The board filters and
// searches on the list; anyone in the space reads it.
export async function GET(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "viewer");
  if (!guard.ok) return guard.response;
  const catalog = await catalogOf(db(), guard.space.id);
  return NextResponse.json({ ...catalog, role: guard.role, now: new Date().toISOString() }, { headers: { "Cache-Control": "no-store" } });
}
