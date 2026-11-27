import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { memberId } from "@/lib/create/store";
import { addVersion } from "@/lib/drive/store";
import { guardSpaceRow } from "@/lib/guard";

const Body = z.object({ assetId: z.string().uuid(), note: z.string().max(500).optional() });

// A new version of a file from a new upload; an imported file takes its versions from its source only.
export async function POST(req: Request, ctx: { params: Promise<{ slug: string; id: string }> }) {
  const { slug, id } = await ctx.params;
  const guard = await guardSpaceRow(req, slug, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success || !/^[0-9a-f-]{36}$/.test(id)) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member of this workspace" }, { status: 403 });
  const out = await addVersion(d, { spaceId: guard.space.id, fileId: id, assetId: parsed.data.assetId, memberId: me, note: parsed.data.note ?? null });
  if ("error" in out) return NextResponse.json({ error: out.error }, { status: out.status });
  return NextResponse.json(out, { status: 201 });
}
