import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { filesIn } from "@/lib/drive/store";
import { guardSpaceRow } from "@/lib/guard";

// The files of one folder, each with its current version.
export async function GET(req: Request, ctx: { params: Promise<{ slug: string; id: string }> }) {
  const { slug, id } = await ctx.params;
  const guard = await guardSpaceRow(req, slug, "viewer");
  if (!guard.ok) return guard.response;
  if (!/^[0-9a-f-]{36}$/.test(id)) return NextResponse.json({ error: "no such folder" }, { status: 404 });
  return NextResponse.json({ files: await filesIn(db(), guard.space.id, id) }, { headers: { "Cache-Control": "no-store" } });
}
