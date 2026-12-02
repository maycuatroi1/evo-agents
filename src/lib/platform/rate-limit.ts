import { sql } from "drizzle-orm";
import type { ControlDb } from "@/db/control/client";
import { platformRateLimits } from "@/db/control/schema";

// Fixed-window rate limits of the root domain (sign-up, the console's sign-in), kept in the control plane so every
// replica counts together. One upsert per hit: a window past its end starts again at 1.

export interface Limit {
  max: number;
  windowMs: number;
}

/** Count one hit on `key`; whether it is still within `limit`. */
export async function hit(control: ControlDb, key: string, limit: Limit, now: number = Date.now()): Promise<boolean> {
  const at = new Date(now);
  const since = new Date(now - limit.windowMs);
  const [row] = await control
    .insert(platformRateLimits)
    .values({ key, count: 1, windowStart: at })
    .onConflictDoUpdate({
      target: platformRateLimits.key,
      set: {
        count: sql`CASE WHEN ${platformRateLimits.windowStart} <= ${since.toISOString()}::timestamptz THEN 1 ELSE ${platformRateLimits.count} + 1 END`,
        windowStart: sql`CASE WHEN ${platformRateLimits.windowStart} <= ${since.toISOString()}::timestamptz THEN ${at.toISOString()}::timestamptz ELSE ${platformRateLimits.windowStart} END`,
      },
    })
    .returning({ count: platformRateLimits.count });
  return (row?.count ?? 1) <= limit.max;
}

/** The client's address as the proxy in front of the app gives it, for a rate limit's key. */
export function clientIp(req: Request): string {
  const fwd = req.headers.get("x-forwarded-for")?.split(",")[0]?.trim();
  return fwd || req.headers.get("x-real-ip")?.trim() || "unknown";
}
