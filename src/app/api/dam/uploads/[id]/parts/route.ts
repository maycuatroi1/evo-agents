import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { loadAsset } from "@/lib/dam/asset";
import { bucket } from "@/lib/dam/bucket";
import { MAX_PARTS, presignParts } from "@/lib/dam/s3";
import { guardUploadOwner } from "@/lib/guard";
import { currentSession } from "@/lib/session";

const Body = z.object({ partNumbers: z.array(z.number().int().min(1).max(MAX_PARTS)).min(1).max(200) });

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  if (!(await currentSession())) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const asset = await loadAsset(db(), (await ctx.params).id);
  if (!asset || asset.status !== "uploading" || !asset.uploadId) {
    return NextResponse.json({ error: "no such upload" }, { status: 404 });
  }
  const guard = await guardUploadOwner(req, asset);
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const urls = await presignParts(await bucket(), asset.objectKey, asset.uploadId, parsed.data.partNumbers);
  return NextResponse.json({ parts: urls });
}
