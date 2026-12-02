import { randomUUID } from "node:crypto";
import { eq } from "drizzle-orm";
import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { assets, members, spaces } from "@/db/schema";
import { bucket } from "@/lib/dam/bucket";
import { objectKey, planParts, startUpload } from "@/lib/dam/s3";
import { guardSpace } from "@/lib/guard";

const Body = z.object({
  space: z.string().min(1),
  name: z.string().min(1).max(255),
  contentType: z.string().min(3).max(127),
  size: z.number().int().positive(),
});

export async function POST(req: Request) {
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const { space, name, contentType, size } = parsed.data;
  const guard = await guardSpace(req, space, "member");
  if (!guard.ok) return guard.response;
  let plan;
  try {
    plan = planParts(size);
  } catch {
    return NextResponse.json({ error: "size out of range" }, { status: 400 });
  }
  const d = db();
  const [sp] = await d.select({ id: spaces.id }).from(spaces).where(eq(spaces.slug, space));
  const [me] = await d.select({ id: members.id }).from(members).where(eq(members.hubLogin, guard.session.login));
  if (!sp || !me) return NextResponse.json({ error: "unknown space" }, { status: 404 });
  const assetId = randomUUID();
  const key = objectKey(sp.id, assetId, name);
  const uploadId = await startUpload(await bucket(), key, contentType);
  await d.insert(assets).values({
    id: assetId,
    spaceId: sp.id,
    objectKey: key,
    name,
    contentType,
    size,
    uploadId,
    createdBy: me.id,
  });
  return NextResponse.json({ assetId, ...plan });
}
