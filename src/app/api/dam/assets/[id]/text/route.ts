import { NextResponse } from "next/server";
import { eq } from "drizzle-orm";
import { db } from "@/db/client";
import { spaces } from "@/db/schema";
import { loadAsset } from "@/lib/dam/asset";
import { bucket } from "@/lib/dam/bucket";
import { assetText } from "@/lib/docs/store";
import { guardSpace } from "@/lib/guard";
import { currentSession } from "@/lib/session";

// The text of a document asset (PDF, DOCX, TXT, MD), as it was extracted on upload or import: the brief box fills the
// Context step from it. A scanned PDF with no text layer answers status no_text.
export async function GET(req: Request, ctx: { params: Promise<{ id: string }> }) {
  if (!(await currentSession())) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const d = db();
  const asset = await loadAsset(d, (await ctx.params).id);
  if (!asset || asset.status !== "ready") return NextResponse.json({ error: "no such asset" }, { status: 404 });
  const guard = await guardSpace(req, asset.space, "viewer");
  if (!guard.ok) return guard.response;
  const [space] = await d.select({ id: spaces.id }).from(spaces).where(eq(spaces.slug, asset.space));
  const out = await assetText(d, await bucket(), space!.id, asset.id);
  if (!out) return NextResponse.json({ error: "no such asset" }, { status: 404 });
  return NextResponse.json(out, { headers: { "Cache-Control": "no-store" } });
}
