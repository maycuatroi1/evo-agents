import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { createCollection } from "@/lib/assets/store";
import { guardSpaceRow } from "@/lib/guard";

const Body = z.object({ name: z.string().trim().min(1).max(80) });

// A new collection of the space's assets; a member makes one.
export async function POST(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "a collection needs a name" }, { status: 400 });
  const row = await createCollection(db(), guard.space.id, parsed.data.name.replace(/\s+/g, " "), guard.session.login);
  return NextResponse.json(row, { status: 201 });
}
