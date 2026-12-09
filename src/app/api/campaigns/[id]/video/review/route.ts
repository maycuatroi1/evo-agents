import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { guardCampaign } from "@/lib/guard";
import { submitCut } from "@/lib/video/submit";

export const dynamic = "force-dynamic";

const Body = z.object({ renderId: z.string().uuid() });

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const made = await submitCut(db(), guard.campaign, guard.session, parsed.data.renderId);
  if (!made.ok) return NextResponse.json({ error: made.error, ...(made.code ? { code: made.code } : {}) }, { status: made.status });
  return NextResponse.json({ id: made.row.id, version: made.row.version, status: made.status }, { status: 201 });
}
