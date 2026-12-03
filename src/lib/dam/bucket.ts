import type { S3Client } from "@aws-sdk/client-s3";
import type { Org } from "../tenant/context";
import { currentOrg } from "../tenant/request";
import { config, type S3Access } from "../config";
import { makeS3, type Bucket } from "./s3";

// The media bucket of the organization the code runs for (entered with runInOrg, else the request's), reached with the
// organization's own access key, whose policy names that bucket alone: every object it reads or writes and every URL
// it presigns is the organization's. An organization brought in with a bucket of its own and no key of its own is
// reached with the platform's keys.
const g = globalThis as unknown as { __wsS3Clients?: Map<string, S3Client> };

/** The bucket service's access for `org`, at `endpoint` (the platform's, unless given). */
export function orgS3Access(org: Pick<Org, "bucketKey">, endpoint?: string): S3Access {
  const platform = config().s3;
  const key = org.bucketKey;
  return {
    ...platform,
    endpoint: endpoint ?? platform.endpoint,
    ...(key ? { accessKeyId: key.accessKeyId, secretAccessKey: key.secretAccessKey } : {}),
  };
}

/** The organization's bucket, with a client per key and endpoint kept for the process. */
export function orgBucket(org: Pick<Org, "bucket" | "bucketKey">, endpoint?: string): Bucket {
  const access = orgS3Access(org, endpoint);
  const clients = (g.__wsS3Clients ??= new Map());
  const id = `${access.endpoint ?? ""}|${access.accessKeyId}|${access.secretAccessKey.length}:${access.secretAccessKey.slice(-4)}`;
  let s3 = clients.get(id);
  if (!s3) {
    s3 = makeS3(access);
    clients.set(id, s3);
  }
  return { s3, bucket: org.bucket };
}

export async function bucket(): Promise<Bucket> {
  return orgBucket(await currentOrg());
}
