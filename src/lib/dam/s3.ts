import {
  AbortMultipartUploadCommand,
  CompleteMultipartUploadCommand,
  CreateMultipartUploadCommand,
  GetObjectCommand,
  S3Client,
  UploadPartCommand,
} from "@aws-sdk/client-s3";
import { getSignedUrl } from "@aws-sdk/s3-request-presigner";
import type { Config } from "../config";

// Media goes between the browser and the bucket on presigned URLs: it never passes through the BFF or the hub.
// A presigned GET answers HTTP Range natively, so a player seeks inside a multi-GB file.

export const MIN_PART = 5 * 1024 * 1024;
export const MAX_PARTS = 10_000;
export const DEFAULT_PART = 16 * 1024 * 1024;
export const MAX_OBJECT = 5 * 1024 ** 4;

export function makeS3(cfg: Config["s3"]): S3Client {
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

export interface Bucket {
  s3: S3Client;
  bucket: string;
}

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
