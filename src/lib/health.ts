import { HeadBucketCommand } from "@aws-sdk/client-s3";
import { sql } from "drizzle-orm";
import { db } from "@/db/client";
import { config } from "./config";
import { makeS3 } from "./dam/s3";
import type { Probe } from "./dashboard/metrics";

const TIMEOUT_MS = 3000;

async function timed(name: string, check: () => Promise<unknown>): Promise<Probe> {
  const start = Date.now();
  try {
    await Promise.race([
      check(),
      new Promise((_, reject) => setTimeout(() => reject(new Error("timed out")), TIMEOUT_MS)),
    ]);
    return { name, ok: true, ms: Date.now() - start };
  } catch {
    // The reason stays in the server: a probe says up or down, never a host, a key or an error text.
    return { name, ok: false, ms: null };
  }
}

const SERVICES = ["database", "hub", "media bucket"] as const;

/** The services the workspace needs: its settings, its database, the hub and the media bucket. With a setting
 * missing, nothing else can be reached: every probe reports down instead of the readiness check failing. */
export async function probeAll(): Promise<Probe[]> {
  let cfg: ReturnType<typeof config>;
  try {
    cfg = config();
  } catch {
    return [{ name: "configuration", ok: false, ms: null }, ...SERVICES.map((name) => ({ name, ok: false, ms: null }))];
  }
  return Promise.all([
    { name: "configuration", ok: true, ms: 0 },
    timed("database", () => db().execute(sql`select 1`)),
    timed("hub", async () => {
      const res = await fetch(`${cfg.hubUrl}/v1/health`, { cache: "no-store" });
      if (!res.ok) throw new Error(String(res.status));
    }),
    timed("media bucket", () => makeS3(cfg.s3).send(new HeadBucketCommand({ Bucket: cfg.s3.bucket }))),
  ]);
}
