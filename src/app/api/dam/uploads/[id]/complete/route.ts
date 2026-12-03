import { eq } from "drizzle-orm";
import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { assets } from "@/db/schema";
import { loadAsset } from "@/lib/dam/asset";
import { bucket } from "@/lib/dam/bucket";
import { MAX_PARTS, completeUpload } from "@/lib/dam/s3";
import { extractAssetText } from "@/lib/docs/store";
import { guardUploadOwner } from "@/lib/guard";
import { currentSession } from "@/lib/session";

const Body = z.object({
  parts: z.array(z.object({ partNumber: z.number().int().min(1).max(MAX_PARTS), etag: z.string().min(1) })).min(1),
});

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  if (!(await currentSession())) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const d = db();
  const asset = await loadAsset(d, (await ctx.params).id);
  if (!asset || asset.status !== "uploading" || !asset.uploadId) {
    return NextResponse.json({ error: "no such upload" }, { status: 404 });
  }
  const guard = await guardUploadOwner(req, asset);
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  await completeUpload(await bucket(), asset.objectKey, asset.uploadId, parsed.data.parts);
  await d.update(assets).set({ status: "ready", uploadId: null }).where(eq(assets.id, asset.id));
  // A document's text is read now, kept with the asset; the upload is done whether or not its text could be read.
  const text = await extractAssetText(d, await bucket(), asset.id).catch(() => null);
  return NextResponse.json({ ok: true, text: text ? { status: text.status, length: text.text.length, cut: text.cut } : null });
}
