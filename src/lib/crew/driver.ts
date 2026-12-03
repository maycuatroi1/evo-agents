import { and, eq, isNotNull, sql } from "drizzle-orm";
import type { Db } from "@/db/client";
import { threads } from "@/db/schema";
import { config } from "../config";
import { loadCampaign, type Campaign } from "../create/store";
import { hubAs } from "../hub-as";
import { seal, unseal } from "../seal";
import { crewRuntimeFor, syncIfDue } from "./campaign";
import type { EachOrg } from "../tenant/each";

// The crew goes on while nobody watches its thread. A viewer's stream reads the hub's runs and hands out the next
// tasks; without one, a crew whose hub run ended waited for the next person to open the thread. Whoever starts or
// resumes the crew lets the server act for them on it: their hub session, sealed under SESSION_KEY, is kept on the
// thread until it ends, and a worker of each replica follows every running crew with it (claimSync keeps one reader
// per thread at a time). A stopped crew forgets it; an ended session leaves the crew to its next viewer.

interface Sealed {
  token: string;
  login: string;
}

export async function rememberDriver(db: Db, threadId: string, session: { token: string; login: string; expiresAt: string }, key = config().sessionKey): Promise<void> {
  const box = seal(key, { token: session.token, login: session.login } satisfies Sealed);
  await db.update(threads).set({ driver: { box, expiresAt: session.expiresAt } }).where(eq(threads.id, threadId));
}

export async function forgetDriver(db: Db, threadId: string): Promise<void> {
  await db.update(threads).set({ driver: null }).where(eq(threads.id, threadId));
}

/** The threads whose crew is running, with a driver whose session has not ended. */
export async function drivenThreads(db: Db): Promise<{ id: string; campaignId: string; box: string }[]> {
  const rows = await db
    .select({ id: threads.id, campaignId: threads.campaignId, driver: threads.driver })
    .from(threads)
    .where(and(isNotNull(threads.driver), sql`${threads.state} #>> '{crew,status}' = 'running'`, sql`(${threads.driver} ->> 'expiresAt')::timestamptz > now()`));
  return rows.flatMap((r) => (r.driver ? [{ id: r.id, campaignId: r.campaignId, box: r.driver.box }] : []));
}

export type FollowCrew = (db: Db, threadId: string, campaign: Campaign, token: string) => Promise<void>;

/** Read the crew's hub runs as its driver and hand out what they made ready, as a viewer's stream does. */
const follow: FollowCrew = async (db, threadId, campaign, token) => {
  const { runtime } = await crewRuntimeFor(db, campaign, hubAs(token));
  await syncIfDue(db, threadId, runtime);
};

/** One pass over the running crews: how many were read. A thread that fails is logged and left to the next pass. */
export async function driveOnce(db: Db, key = config().sessionKey, run: FollowCrew = follow): Promise<number> {
  let n = 0;
  for (const t of await drivenThreads(db)) {
    const who = unseal<Sealed>(key, t.box);
    if (!who) continue;
    try {
      const campaign = await loadCampaign(db, t.campaignId);
      if (!campaign?.hubProject) continue;
      await run(db, t.id, campaign, who.token);
      n += 1;
    } catch (e) {
      // Never the token: the thread and the error's message only.
      console.error(`crew driver: thread ${t.id}: ${e instanceof Error ? e.message : "failed"}`);
    }
  }
  return n;
}

const g = globalThis as typeof globalThis & { __wsCrewDriver?: ReturnType<typeof setInterval> };

/** Follow the running crews of every organization `each` lists every `everyMs`, once per process. */
export function startCrewDriver(db: () => Db, each: EachOrg, everyMs = 5000): void {
  if (g.__wsCrewDriver) return;
  let busy = false;
  g.__wsCrewDriver = setInterval(() => {
    if (busy) return;
    busy = true;
    each(() => driveOnce(db()))
      .catch((e: unknown) => console.error(`crew driver: ${e instanceof Error ? e.message : "failed"}`))
      .finally(() => {
        busy = false;
      });
  }, everyMs);
}
