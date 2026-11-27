import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { memberId } from "@/lib/create/store";
import { cleanName } from "@/lib/drive/model";
import { addFile } from "@/lib/drive/store";
import { guardSpaceRow } from "@/lib/guard";

const Body = z.object({
  folderId: z.string().uuid(),
  assetId: z.string().uuid(),
  name: z.string().max(200).optional(),
  note: z.string().max(500).optional(),
});

// A new file in a folder: the browser sent its bytes to the bucket with the multipart upload (src/lib/dam), this
// files the asset as the first version. Not in an imported folder.
export async function POST(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member of this workspace" }, { status: 403 });
  const name = parsed.data.name ? cleanName(parsed.data.name) : null;
  const out = await addFile(d, { spaceId: guard.space.id, folderId: parsed.data.folderId, assetId: parsed.data.assetId, memberId: me, name: name ?? undefined, note: parsed.data.note ?? null });
  if ("error" in out) return NextResponse.json({ error: out.error }, { status: out.status });
  return NextResponse.json(out, { status: 201 });
}
