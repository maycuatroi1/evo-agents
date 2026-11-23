import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { checkBrain } from "@/lib/brain/check";
import { loadBrain } from "@/lib/brain/store";
import { guardSpaceRow } from "@/lib/guard";

const Body = z.object({ text: z.string().min(1).max(64_000) });

/** Layer 2's banned terms and layer 5's standards on a text: nothing is stored and nothing leaves. */
export async function POST(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "viewer");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  return NextResponse.json(checkBrain(parsed.data.text, await loadBrain(db(), guard.space)));
}
