import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { deleteCollection } from "@/lib/assets/store";
import { guardSpaceRow } from "@/lib/guard";

// Remove a collection; its assets stay. A team lead and above.
export async function DELETE(req: Request, ctx: { params: Promise<{ slug: string; id: string }> }) {
  const { slug, id } = await ctx.params;
  const guard = await guardSpaceRow(req, slug, "team_lead");
  if (!guard.ok) return guard.response;
  if (!/^[0-9a-f-]{36}$/.test(id) || !(await deleteCollection(db(), guard.space.id, id))) return NextResponse.json({ error: "no such collection" }, { status: 404 });
  return new NextResponse(null, { status: 204 });
}
