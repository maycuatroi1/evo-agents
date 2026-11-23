import { config } from "../config";
import { makeS3, type Bucket } from "./s3";

const g = globalThis as unknown as { __wsBucket?: Bucket };

export function bucket(): Bucket {
  const cfg = config().s3;
  g.__wsBucket ??= { s3: makeS3(cfg), bucket: cfg.bucket };
  return g.__wsBucket;
}
