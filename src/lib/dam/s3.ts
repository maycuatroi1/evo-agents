import {
  AbortMultipartUploadCommand,
  CompleteMultipartUploadCommand,
  CreateMultipartUploadCommand,
  GetObjectCommand,
  PutObjectCommand,
  S3Client,
  UploadPartCommand,
} from "@aws-sdk/client-s3";
import { getSignedUrl } from "@aws-sdk/s3-request-presigner";
import type { S3Access } from "../config";

// Media goes between the browser and the bucket on presigned URLs: it never passes through the BFF or the hub.
// A presigned GET answers HTTP Range natively, so a player seeks inside a multi-GB file.

export const MIN_PART = 5 * 1024 * 1024;
export const MAX_PARTS = 10_000;
export const DEFAULT_PART = 16 * 1024 * 1024;
export const MAX_OBJECT = 5 * 1024 ** 4;

export function makeS3(cfg: S3Access): S3Client {
  return new S3Client({
    region: cfg.region,
    endpoint: cfg.endpoint,
    forcePathStyle: Boolean(cfg.endpoint),
    credentials: { accessKeyId: cfg.accessKeyId, secretAccessKey: cfg.secretAccessKey },
  });
}

export function planParts(size: number): { partSize: number; partCount: number } {
  if (!Number.isSafeInteger(size) || size <= 0 || size > MAX_OBJECT) throw new RangeError("size out of range");
  const partSize = Math.max(DEFAULT_PART, Math.ceil(size / (MAX_PARTS - 1)));
  return { partSize, partCount: Math.ceil(size / partSize) };
}

export function objectKey(spaceId: string, assetId: string, name: string): string {
  const safe = name.normalize("NFKD").replace(/[^A-Za-z0-9._-]+/g, "_").replace(/\.{2,}/g, ".").replace(/^\./, "").slice(-120) || "file";
  return `spaces/${spaceId}/${assetId}/${safe}`;
}

/** The asset an object key, or a presigned URL of one, names; null for anything else. */
export function assetIdInKey(keyOrUrl: string | null | undefined): string | null {
  const m = /spaces\/[0-9a-f-]{36}\/([0-9a-f-]{36})\//.exec(keyOrUrl ?? "");
  return m ? m[1]! : null;
}

export interface Bucket {
  s3: S3Client;
  bucket: string;
}

/** Where a worker or a request gets the media bucket of the organization it runs for. */
export type BucketOf = () => Bucket | Promise<Bucket>;

export async function startUpload(b: Bucket, key: string, contentType: string): Promise<string> {
  const out = await b.s3.send(new CreateMultipartUploadCommand({ Bucket: b.bucket, Key: key, ContentType: contentType }));
  if (!out.UploadId) throw new Error("the bucket gave no upload id");
  return out.UploadId;
}

export async function presignParts(
  b: Bucket,
  key: string,
  uploadId: string,
  partNumbers: number[],
  expiresIn = 3600,
): Promise<{ partNumber: number; url: string }[]> {
  return Promise.all(
    partNumbers.map(async (partNumber) => {
      if (!Number.isInteger(partNumber) || partNumber < 1 || partNumber > MAX_PARTS) throw new RangeError("bad part");
      const url = await getSignedUrl(
        b.s3,
        new UploadPartCommand({ Bucket: b.bucket, Key: key, UploadId: uploadId, PartNumber: partNumber }),
        { expiresIn },
      );
      return { partNumber, url };
    }),
  );
}

export async function completeUpload(
  b: Bucket,
  key: string,
  uploadId: string,
  parts: { partNumber: number; etag: string }[],
): Promise<void> {
  const sorted = [...parts].sort((a, c) => a.partNumber - c.partNumber);
  await b.s3.send(
    new CompleteMultipartUploadCommand({
      Bucket: b.bucket,
      Key: key,
      UploadId: uploadId,
      MultipartUpload: { Parts: sorted.map((p) => ({ PartNumber: p.partNumber, ETag: p.etag })) },
    }),
  );
}

export async function abortUpload(b: Bucket, key: string, uploadId: string): Promise<void> {
  await b.s3.send(new AbortMultipartUploadCommand({ Bucket: b.bucket, Key: key, UploadId: uploadId }));
}

export function presignDownload(b: Bucket, key: string, expiresIn = 900): Promise<string> {
  return getSignedUrl(b.s3, new GetObjectCommand({ Bucket: b.bucket, Key: key }), { expiresIn });
}

/** Copy a stream into the bucket from the server: one PUT when it fits in one part, else the multipart upload in
 * parts of DEFAULT_PART, aborted on any failure so no part is left behind. The bytes written. */
export async function putStream(b: Bucket, key: string, contentType: string, body: AsyncIterable<Uint8Array>, max = MAX_OBJECT): Promise<number> {
  let buf: Uint8Array[] = [];
  let held = 0;
  let total = 0;
  let uploadId: string | null = null;
  const parts: { partNumber: number; etag: string }[] = [];
  const flush = async () => {
    const chunk = Buffer.concat(buf, held);
    buf = [];
    held = 0;
    uploadId ??= await startUpload(b, key, contentType);
    const partNumber = parts.length + 1;
    const out = await b.s3.send(new UploadPartCommand({ Bucket: b.bucket, Key: key, UploadId: uploadId, PartNumber: partNumber, Body: chunk }));
    parts.push({ partNumber, etag: out.ETag ?? "" });
  };
  try {
    for await (const piece of body) {
      total += piece.byteLength;
      if (total > max) throw new RangeError("the file is larger than allowed");
      buf.push(piece);
      held += piece.byteLength;
      if (held >= DEFAULT_PART) await flush();
    }
    if (!uploadId) {
      await b.s3.send(new PutObjectCommand({ Bucket: b.bucket, Key: key, Body: Buffer.concat(buf, held), ContentType: contentType }));
      return total;
    }
    if (held > 0) await flush();
    await completeUpload(b, key, uploadId, parts);
    return total;
  } catch (e) {
    if (uploadId) await abortUpload(b, key, uploadId).catch(() => undefined);
    throw e;
  }
}

/** Read an object back into memory, up to `max` bytes: a RangeError past it, so a large file is never held whole. */
export async function readObject(b: Bucket, key: string, max: number): Promise<Uint8Array> {
  const out = await b.s3.send(new GetObjectCommand({ Bucket: b.bucket, Key: key }));
  if (typeof out.ContentLength === "number" && out.ContentLength > max) throw new RangeError("the file is larger than allowed");
  const body = out.Body as AsyncIterable<Uint8Array> | undefined;
  if (!body) return new Uint8Array();
  const parts: Uint8Array[] = [];
  let total = 0;
  for await (const piece of body) {
    total += piece.byteLength;
    if (total > max) throw new RangeError("the file is larger than allowed");
    parts.push(piece);
  }
  return Buffer.concat(parts, total);
}
