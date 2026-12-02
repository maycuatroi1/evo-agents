import { and, eq } from "drizzle-orm";
import type { Db } from "@/db/client";
import { assets } from "@/db/schema";
import { readObject, type Bucket } from "../dam/s3";
import { MAX_EXTRACT_BYTES, docKind, extractText, type TextStatus } from "./extract";

// The text of a document asset, read back from the bucket once its bytes are there and kept with the asset: the
// brief box, the space's knowledge and a Drive file's version read it from the row, never the file again.

export interface AssetText {
  status: TextStatus;
  text: string;
  cut: boolean;
}

/** Extract and keep the text of a ready asset; null when it is not a document of the space. A file past the size cap
 * is marked too_large without being read. */
export async function extractAssetText(db: Db, bucket: Bucket, assetId: string, spaceId?: string): Promise<AssetText | null> {
  const [a] = await db
    .select({ id: assets.id, objectKey: assets.objectKey, name: assets.name, contentType: assets.contentType, size: assets.size })
    .from(assets)
    .where(spaceId ? and(eq(assets.id, assetId), eq(assets.spaceId, spaceId), eq(assets.status, "ready")) : and(eq(assets.id, assetId), eq(assets.status, "ready")));
  if (!a || !docKind(a.contentType, a.name)) return null;
  let out: AssetText;
  if (a.size !== null && a.size > MAX_EXTRACT_BYTES) out = { status: "too_large", text: "", cut: false };
  else {
    try {
      out = await extractText(await readObject(bucket, a.objectKey, MAX_EXTRACT_BYTES), a.contentType, a.name);
    } catch (e) {
      out = { status: e instanceof RangeError ? "too_large" : "failed", text: "", cut: false };
    }
  }
  await db.update(assets).set({ text: out.text || null, textStatus: out.status, textExtractedAt: new Date() }).where(eq(assets.id, a.id));
  return out;
}

/** The text kept with an asset of the space, extracting it first when it was never read. */
export async function assetText(db: Db, bucket: Bucket, spaceId: string, assetId: string): Promise<(AssetText & { name: string }) | null> {
  const [a] = await db
    .select({ name: assets.name, contentType: assets.contentType, text: assets.text, textStatus: assets.textStatus })
    .from(assets)
    .where(and(eq(assets.id, assetId), eq(assets.spaceId, spaceId), eq(assets.status, "ready")));
  if (!a) return null;
  if (a.textStatus) return { name: a.name, status: a.textStatus, text: a.text ?? "", cut: false };
  if (!docKind(a.contentType, a.name)) return { name: a.name, status: "unsupported", text: "", cut: false };
  const out = await extractAssetText(db, bucket, assetId, spaceId);
  return out ? { name: a.name, ...out } : null;
}
