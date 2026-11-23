import { S3Client } from "@aws-sdk/client-s3";
import { describe, expect, it } from "vitest";
import { canManageUpload } from "@/lib/dam/asset";
import {
  DEFAULT_PART,
  MAX_PARTS,
  objectKey,
  planParts,
  presignDownload,
  presignParts,
} from "@/lib/dam/s3";

const bucket = {
  bucket: "media",
  s3: new S3Client({
    region: "auto",
    endpoint: "https://store.test",
    forcePathStyle: true,
    credentials: { accessKeyId: "AK", secretAccessKey: "SK" },
  }),
};

describe("multipart plan", () => {
  it("uses the default part for a normal file", () => {
    expect(planParts(40 * 1024 * 1024)).toEqual({ partSize: DEFAULT_PART, partCount: 3 });
  });
  it("grows the part so a multi-GB file stays under 10000 parts", () => {
    const size = 400 * 1024 ** 3;
    const { partSize, partCount } = planParts(size);
    expect(partCount).toBeLessThan(MAX_PARTS);
    expect(partSize * partCount).toBeGreaterThanOrEqual(size);
  });
  it("refuses an empty, fractional or absurd size", () => {
    for (const bad of [0, -1, 1.5, 6 * 1024 ** 4]) expect(() => planParts(bad)).toThrow(RangeError);
  });
});

describe("object keys", () => {
  it("keeps a file under its space and strips path tricks", () => {
    const key = objectKey("space-1", "asset-1", "../../etc/pass wd.mov");
    expect(key.startsWith("spaces/space-1/asset-1/")).toBe(true);
    expect(key).not.toContain("..");
    expect(key.split("/")).toHaveLength(4);
  });
});

describe("presigned URLs", () => {
  it("signs one upload URL per part number", async () => {
    const parts = await presignParts(bucket, "spaces/s/a/f.mov", "UP1", [1, 2, 3]);
    expect(parts.map((p) => p.partNumber)).toEqual([1, 2, 3]);
    const u = new URL(parts[1]!.url);
    expect(u.host).toBe("store.test");
    expect(u.searchParams.get("partNumber")).toBe("2");
    expect(u.searchParams.get("uploadId")).toBe("UP1");
    expect(u.searchParams.get("X-Amz-Signature")).toBeTruthy();
  });
  it("refuses a part number the bucket would", async () => {
    await expect(presignParts(bucket, "k", "u", [0])).rejects.toThrow(RangeError);
    await expect(presignParts(bucket, "k", "u", [MAX_PARTS + 1])).rejects.toThrow(RangeError);
  });
  it("signs a download straight to the bucket, so a player's Range goes there and not through the app", async () => {
    const url = new URL(await presignDownload(bucket, "spaces/s/a/f.mov", 600));
    expect(url.host).toBe("store.test");
    expect(url.searchParams.get("X-Amz-Expires")).toBe("600");
    // Range is not a signed header: the player may send it with any value.
    expect(url.searchParams.get("X-Amz-SignedHeaders")).not.toContain("range");
  });
});

describe("who may abort or complete an upload", () => {
  it("lets the starter and team leads and above, not another member", () => {
    expect(canManageUpload("member", "m1", "m1")).toBe(true);
    expect(canManageUpload("member", "m1", "m2")).toBe(false);
    expect(canManageUpload("viewer", "m1", null)).toBe(false);
    expect(canManageUpload("team_lead", "m1", "m2")).toBe(true);
    expect(canManageUpload("cmo", "m1", null)).toBe(true);
  });
});
