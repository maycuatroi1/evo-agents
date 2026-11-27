import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { previewKind } from "@/lib/drive/model";
import { fileDetail } from "@/lib/drive/store";
import { guardSpaceRow } from "@/lib/guard";

// One file with every version. The preview and the download read the version's asset through /api/dam/assets/[id]/url.
export async function GET(req: Request, ctx: { params: Promise<{ slug: string; id: string }> }) {
  const { slug, id } = await ctx.params;
  const guard = await guardSpaceRow(req, slug, "viewer");
  if (!guard.ok) return guard.response;
  const detail = await fileDetail(db(), guard.space.id, id);
  if (!detail) return NextResponse.json({ error: "no such file" }, { status: 404 });
  return NextResponse.json({ ...detail, preview: previewKind(detail.file.contentType, detail.file.name), role: guard.role }, { headers: { "Cache-Control": "no-store" } });
}
