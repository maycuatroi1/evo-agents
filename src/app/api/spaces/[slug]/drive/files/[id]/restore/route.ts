import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { memberId } from "@/lib/create/store";
import { restoreVersion } from "@/lib/drive/store";
import { guardSpaceRow } from "@/lib/guard";

const Body = z.object({ version: z.number().int().min(1) });

// Restore an older version: it becomes the newest as a new version, and every version stays.
export async function POST(req: Request, ctx: { params: Promise<{ slug: string; id: string }> }) {
  const { slug, id } = await ctx.params;
  const guard = await guardSpaceRow(req, slug, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success || !/^[0-9a-f-]{36}$/.test(id)) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member of this workspace" }, { status: 403 });
  const out = await restoreVersion(d, { spaceId: guard.space.id, fileId: id, version: parsed.data.version, memberId: me });
  if ("error" in out) return NextResponse.json({ error: out.error }, { status: out.status });
  return NextResponse.json(out, { status: 201 });
}
