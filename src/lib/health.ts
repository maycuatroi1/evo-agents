import { HeadBucketCommand } from "@aws-sdk/client-s3";
import { sql } from "drizzle-orm";
import { db } from "@/db/client";
import { config } from "./config";
import { bucket } from "./dam/bucket";
import { currentOrgSlug } from "./tenant/request";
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

const SERVICES = ["database", "hub", "media bucket", "render"] as const;

/** The services the workspace needs: its settings, its database, the hub, the media bucket and the render service
 * that exports the Video screen's MP4 (down when the deployment names none). On an organization's host the database
 * and the bucket are that organization's; on the root domain and the internal address, where there is no
 * organization, the database is the control plane and no bucket is probed. With a setting
 * missing, nothing else can be reached: every probe reports down instead of the readiness check failing. */
export async function probeAll(): Promise<Probe[]> {
  let cfg: ReturnType<typeof config>;
  try {
    cfg = config();
  } catch {
    return [{ name: "configuration", ok: false, ms: null }, ...SERVICES.map((name) => ({ name, ok: false, ms: null }))];
  }
  const org = await currentOrgSlug();
  const probes = await Promise.all([
    { name: "configuration", ok: true, ms: 0 },
    org
      ? timed("database", () => db().execute(sql`select 1`))
      : timed("database", async () => (await import("@/db/control/client")).controlDb().execute(sql`select 1`)),
    timed("hub", async () => {
      const res = await fetch(`${cfg.hubUrl}/v1/health`, { cache: "no-store" });
      if (!res.ok) throw new Error(String(res.status));
    }),
    org
      ? timed("media bucket", async () => {
          const b = await bucket();
          await b.s3.send(new HeadBucketCommand({ Bucket: b.bucket }));
        })
      : null,
    timed("render", async () => {
      if (!cfg.render) throw new Error("no render service");
      const res = await fetch(`${cfg.render.url}/health`, { cache: "no-store", signal: AbortSignal.timeout(3000) });
      if (!res.ok) throw new Error(String(res.status));
    }),
  ]);
  return probes.filter((p): p is Probe => p !== null);
}
