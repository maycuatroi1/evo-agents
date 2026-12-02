import { createCipheriv, createHash, createHmac, pbkdf2Sync, randomBytes } from "node:crypto";
import { CreateBucketCommand, HeadBucketCommand, type S3Client } from "@aws-sdk/client-s3";

// An organization's bucket and its own access key on MinIO, made through MinIO's admin API with the platform's keys.
// The access key is a service account of the platform's user with an inline policy that names the organization's
// bucket alone: the key reads and writes that bucket and nothing else, whatever its parent may do.
//
// The admin API is called directly (SigV4-signed HTTP), not through `mc`, so the app's image needs no extra binary.
// MinIO wants a request body that carries a credential encrypted under the caller's secret key in madmin's format:
// salt (32) | AEAD id (1) | nonce (8) | a sio-go stream. madmin accepts three AEAD ids; this module uses PBKDF2-SHA256
// with AES-256-GCM (id 2, the FIPS one), the only one Node's crypto has without argon2. It sends nothing it would have
// to decrypt back: whether a call took is read from its status.

export interface StorageAccess {
  endpoint: string;
  region: string;
  accessKeyId: string;
  secretAccessKey: string;
}

/** The policy of an organization's access key: list its bucket, read, write and delete its objects. Nothing else. */
export function bucketPolicy(bucket: string) {
  return {
    Version: "2012-10-17",
    Statement: [
      {
        Effect: "Allow",
        Action: ["s3:GetBucketLocation", "s3:ListBucket", "s3:ListBucketMultipartUploads"],
        Resource: [`arn:aws:s3:::${bucket}`],
      },
      {
        Effect: "Allow",
        Action: ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"],
        Resource: [`arn:aws:s3:::${bucket}/*`],
      },
    ],
  };
}

/** The buckets a policy's statements name. */
export function policyBuckets(policy: ReturnType<typeof bucketPolicy>): string[] {
  const names = policy.Statement.flatMap((s) => s.Resource.map((r) => /^arn:aws:s3:::([^/]+)/.exec(r)?.[1] ?? r));
  return [...new Set(names)];
}

const PBKDF2_AES_GCM = 2;
const PBKDF2_COST = 8192;

/** madmin.EncryptData: `data` encrypted under `password` (the caller's secret key), as MinIO's admin API reads it. */
export function madminEncrypt(password: string, data: Buffer): Buffer {
  const salt = randomBytes(32);
  const key = pbkdf2Sync(Buffer.from(password, "utf8"), salt, PBKDF2_COST, 32, "sha256");
  const nonce = randomBytes(8);
  return Buffer.concat([salt, Buffer.from([PBKDF2_AES_GCM]), nonce, sioStream(key, nonce, data)]);
}

const FRAGMENT = 16 * 1024;

/** A sio-go stream of `data` (github.com/secure-io/sio-go): fragments of 16 KiB, each sealed with AES-256-GCM under
 * the nonce + a little-endian sequence number, the associated data a flag byte (0x80 on the last fragment) and the
 * tag of the stream's own associated data (none here), sealed with sequence number 0. */
function sioStream(key: Buffer, nonce: Buffer, data: Buffer): Buffer {
  const seal = (seq: number, plain: Buffer, aad: Buffer) => {
    const iv = Buffer.alloc(12);
    nonce.copy(iv, 0);
    iv.writeUInt32LE(seq, 8);
    const c = createCipheriv("aes-256-gcm", key, iv);
    c.setAAD(aad);
    return Buffer.concat([c.update(plain), c.final(), c.getAuthTag()]);
  };
  const adTag = seal(0, Buffer.alloc(0), Buffer.alloc(0));
  const out: Buffer[] = [];
  let seq = 1;
  let at = 0;
  // Every full fragment but the last goes out as it is; the last one, full or not, is the final one.
  while (data.length - at > FRAGMENT) {
    out.push(seal(seq++, data.subarray(at, at + FRAGMENT), Buffer.concat([Buffer.from([0x00]), adTag])));
    at += FRAGMENT;
  }
  out.push(seal(seq, data.subarray(at), Buffer.concat([Buffer.from([0x80]), adTag])));
  return Buffer.concat(out);
}

const enc = (s: string) => encodeURIComponent(s).replace(/[!'()*]/g, (c) => `%${c.charCodeAt(0).toString(16).toUpperCase()}`);
const sha256 = (b: Buffer | string) => createHash("sha256").update(b).digest("hex");
const hmac = (key: Buffer | string, s: string) => createHmac("sha256", key).update(s).digest();

/** Sign a request with AWS Signature Version 4 for the s3 service, as MinIO's admin API checks it. */
export function signV4(
  access: StorageAccess,
  method: string,
  url: URL,
  body: Buffer,
  now = new Date(),
): Record<string, string> {
  const amzDate = now.toISOString().replace(/[-:]/g, "").replace(/\.\d{3}/, "");
  const day = amzDate.slice(0, 8);
  const payload = sha256(body);
  const query = [...url.searchParams]
    .map(([k, v]) => [enc(k), enc(v)] as const)
    .sort((a, b) => (a[0] === b[0] ? (a[1] < b[1] ? -1 : 1) : a[0] < b[0] ? -1 : 1))
    .map(([k, v]) => `${k}=${v}`)
    .join("&");
  const headers = { host: url.host, "x-amz-content-sha256": payload, "x-amz-date": amzDate };
  const signed = Object.keys(headers).join(";");
  const canonical = [method, url.pathname, query, ...Object.entries(headers).map(([k, v]) => `${k}:${v}`), "", signed, payload].join("\n");
  const scope = `${day}/${access.region}/s3/aws4_request`;
  const toSign = ["AWS4-HMAC-SHA256", amzDate, scope, sha256(canonical)].join("\n");
  const key = hmac(hmac(hmac(hmac(`AWS4${access.secretAccessKey}`, day), access.region), "s3"), "aws4_request");
  const signature = createHmac("sha256", key).update(toSign).digest("hex");
  return {
    "x-amz-content-sha256": payload,
    "x-amz-date": amzDate,
    authorization: `AWS4-HMAC-SHA256 Credential=${access.accessKeyId}/${scope}, SignedHeaders=${signed}, Signature=${signature}`,
  };
}

export class StorageError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** What provisioning asks of the bucket service. */
export interface StorageAdmin {
  /** Make the bucket, unless it is there. */
  ensureBucket(bucket: string): Promise<void>;
  /** Make the access key with this secret and policy, or set both on the one already there. */
  ensureAccessKey(accessKey: string, secretKey: string, policy: object): Promise<void>;
}

/** The admin of a MinIO server, with the platform's keys. */
export function minioAdmin(access: StorageAccess, s3: S3Client, fetchFn: typeof fetch = fetch): StorageAdmin {
  const call = async (method: string, path: string, query: Record<string, string>, body: Buffer) => {
    const url = new URL(`/minio/admin/v3/${path}`, access.endpoint);
    for (const [k, v] of Object.entries(query)) url.searchParams.set(k, v);
    const res = await fetchFn(url, { method, headers: signV4(access, method, url, body), body: body.length ? new Uint8Array(body) : undefined });
    const text = await res.text().catch(() => "");
    // An error is JSON with a Code; a success body may be encrypted and is not read.
    const code = res.ok ? "" : (/"Code"\s*:\s*"([^"]+)"/.exec(text)?.[1] ?? "");
    return { status: res.status, code };
  };
  const sealed = (value: object) => madminEncrypt(access.secretAccessKey, Buffer.from(JSON.stringify(value), "utf8"));
  return {
    async ensureBucket(bucket) {
      try {
        await s3.send(new HeadBucketCommand({ Bucket: bucket }));
        return;
      } catch (e) {
        const status = (e as { $metadata?: { httpStatusCode?: number } }).$metadata?.httpStatusCode;
        if (status !== 404) throw new StorageError(status ?? 0, `the bucket ${bucket} cannot be checked (${status ?? "no answer"})`);
      }
      try {
        await s3.send(new CreateBucketCommand({ Bucket: bucket }));
      } catch (e) {
        const name = (e as { name?: string }).name;
        if (name !== "BucketAlreadyOwnedByYou") throw new StorageError(409, `the bucket ${bucket} cannot be made (${name ?? "error"})`);
      }
    },
    async ensureAccessKey(accessKey, secretKey, policy) {
      const updated = await call("POST", "update-service-account", { accessKey }, sealed({ newPolicy: policy, newSecretKey: secretKey, newStatus: "on" }));
      if (updated.status >= 200 && updated.status < 300) return;
      const missing = updated.code === "XMinioAdminServiceAccountNotFound" || updated.code === "XMinioAdminNoSuchUser" || updated.status === 404;
      if (!missing) throw new StorageError(updated.status, `the access key cannot be updated (${updated.code || updated.status})`);
      const added = await call("PUT", "add-service-account", {}, sealed({ policy, accessKey, secretKey }));
      if (added.status < 200 || added.status >= 300) throw new StorageError(added.status, `the access key cannot be made (${added.code || added.status})`);
    },
  };
}
