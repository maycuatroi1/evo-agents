import { eq } from "drizzle-orm";
import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { assets } from "@/db/schema";
import { loadAsset } from "@/lib/dam/asset";
import { bucket } from "@/lib/dam/bucket";
import { abortUpload } from "@/lib/dam/s3";
import { guardUploadOwner } from "@/lib/guard";
import { currentSession } from "@/lib/session";

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  if (!(await currentSession())) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const d = db();
  const asset = await loadAsset(d, (await ctx.params).id);
  if (!asset || asset.status !== "uploading" || !asset.uploadId) {
    return NextResponse.json({ error: "no such upload" }, { status: 404 });
  }
  const guard = await guardUploadOwner(req, asset);
  if (!guard.ok) return guard.response;
  await abortUpload(await bucket(), asset.objectKey, asset.uploadId);
  await d.update(assets).set({ status: "aborted", uploadId: null }).where(eq(assets.id, asset.id));
  return NextResponse.json({ ok: true });
}
