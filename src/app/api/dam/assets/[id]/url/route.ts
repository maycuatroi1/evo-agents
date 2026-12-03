import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { loadAsset } from "@/lib/dam/asset";
import { bucket } from "@/lib/dam/bucket";
import { presignDownload } from "@/lib/dam/s3";
import { guardSpace } from "@/lib/guard";
import { currentSession } from "@/lib/session";

// The browser plays the media straight from the bucket on this URL, sending Range headers as a player does.
export async function GET(req: Request, ctx: { params: Promise<{ id: string }> }) {
  if (!(await currentSession())) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const asset = await loadAsset(db(), (await ctx.params).id);
  if (!asset || asset.status !== "ready") return NextResponse.json({ error: "no such asset" }, { status: 404 });
  const guard = await guardSpace(req, asset.space, "viewer");
  if (!guard.ok) return guard.response;
  const url = await presignDownload(await bucket(), asset.objectKey);
  return NextResponse.json({ url, expiresIn: 900 }, { headers: { "Cache-Control": "no-store" } });
}
