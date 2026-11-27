import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { cleanName } from "@/lib/drive/model";
import { createFolder } from "@/lib/drive/store";
import { guardSpaceRow } from "@/lib/guard";

const Body = z.object({
  name: z.string().max(200),
  parentId: z.string().uuid().nullable().default(null),
  campaignId: z.string().uuid().nullable().default(null),
});

// A new folder of the space, or of one of its campaigns; a member makes one.
export async function POST(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  const name = parsed.success ? cleanName(parsed.data.name) : null;
  if (!parsed.success || !name) return NextResponse.json({ error: "a folder needs a name" }, { status: 400 });
  const out = await createFolder(db(), { spaceId: guard.space.id, parentId: parsed.data.parentId, campaignId: parsed.data.campaignId, name, login: guard.session.login });
  if ("error" in out) return NextResponse.json({ error: out.error }, { status: out.status });
  return NextResponse.json(out, { status: 201 });
}
