import type { S3Client } from "@aws-sdk/client-s3";
import { currentOrg } from "../tenant/request";
import { config } from "../config";
import { makeS3, type Bucket } from "./s3";

// The media bucket of the organization the code runs for (entered with runInOrg, else the request's). The bucket
// service and its keys are the platform's; the bucket is the organization's own.
const g = globalThis as unknown as { __wsS3?: S3Client };

export async function bucket(): Promise<Bucket> {
  const org = await currentOrg();
  g.__wsS3 ??= makeS3(config().s3);
  return { s3: g.__wsS3, bucket: org.bucket };
}
