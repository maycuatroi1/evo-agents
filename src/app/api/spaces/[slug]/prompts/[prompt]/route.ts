import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardSpaceRow } from "@/lib/guard";
import { historyOf } from "@/lib/pop/library";
import { templatesOf } from "@/lib/pop/store";

/** Every version of one template, the newest first, each with its own reuse count. */
export async function GET(req: Request, ctx: { params: Promise<{ slug: string; prompt: string }> }) {
  const { slug, prompt } = await ctx.params;
  const guard = await guardSpaceRow(req, slug, "viewer");
  if (!guard.ok) return guard.response;
  const versions = historyOf(await templatesOf(db(), guard.space.id), prompt);
  if (versions.length === 0) return NextResponse.json({ error: "no such template" }, { status: 404 });
  return NextResponse.json({ versions });
}
