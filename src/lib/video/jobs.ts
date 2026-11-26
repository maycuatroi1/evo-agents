import { and, eq } from "drizzle-orm";
import type { Db } from "@/db/client";
import { connectorCalls, connectorJobs } from "@/db/schema";
import type { FallbackNext } from "../connectors/jobs";
import { changeCut, type CutRow } from "./store";
import { fillJobs, pendingJobs, readTimeline, type Settled } from "./timeline";

// The shots and voice-over lines a long provider job makes: the crew puts the job on the cut and answers at once, the
// connectors' worker follows the job (src/lib/connectors/jobs.ts), and the cut takes the job's asset the next time it
// is read after the job settled. A job that failed and fell back follows its fallback: to the fallback's job while it
// runs, to what it made when it ends. Only jobs of the cut's own space are read.

/** How far a chain of fallbacks is followed. */
const MAX_HOPS = 3;
/** A fallback still not written this long after its job failed is taken as lost (the replica stopped). */
const FALLBACK_LOST_MS = 10 * 60 * 1000;

type JobState = Pick<typeof connectorJobs.$inferSelect, "id" | "status" | "error" | "request" | "callId" | "updatedAt">;

const failed = (error: string | null): Settled => ({ media: { kind: "failed", error: (error ?? "the job failed").slice(0, 300) } });

/** What each settled job of `ids` puts on the cut; a job still running is left out. */
export async function settledJobs(db: Db, spaceId: string, ids: string[], now = new Date()): Promise<Map<string, Settled>> {
  const out = new Map<string, Settled>();
  const read = async (id: string): Promise<JobState | undefined> =>
    (
      await db
        .select({ id: connectorJobs.id, status: connectorJobs.status, error: connectorJobs.error, request: connectorJobs.request, callId: connectorJobs.callId, updatedAt: connectorJobs.updatedAt })
        .from(connectorJobs)
        .where(and(eq(connectorJobs.id, id), eq(connectorJobs.spaceId, spaceId)))
    )[0];

  const follow = async (id: string, hop: number): Promise<Settled | null> => {
    const job = await read(id);
    if (!job) return failed("the job is gone");
    if (job.status === "queued" || job.status === "running") return hop ? { media: { kind: "job", jobId: id }, mode: "live" } : null;
    if (job.status === "done") {
      const [call] = await db.select({ assetIds: connectorCalls.assetIds }).from(connectorCalls).where(eq(connectorCalls.id, job.callId));
      const assetId = call?.assetIds[0];
      return assetId ? { media: { kind: "asset", assetId }, mode: "live" } : failed("the job made no media");
    }
    const req = job.request as { next?: FallbackNext; fallingBack?: boolean };
    const next = req.next;
    if (!next) {
      const waiting = req.fallingBack && now.getTime() - job.updatedAt.getTime() < FALLBACK_LOST_MS;
      if (waiting) return hop ? { media: { kind: "job", jobId: id }, mode: "live" } : null;
      return failed(job.error);
    }
    const by = { ...(next.connector ? { connector: next.connector } : {}), ...(next.mode ? { mode: next.mode } : {}) };
    if (next.jobId && hop < MAX_HOPS) {
      const after = await follow(next.jobId, hop + 1);
      return after ? { ...by, ...after, connector: after.connector ?? next.connector ?? undefined } : { ...by, media: { kind: "job", jobId: next.jobId } };
    }
    if (next.assetIds[0]) return { ...by, media: { kind: "asset", assetId: next.assetIds[0] } };
    if (next.status === "sandbox" && next.url) return { ...by, media: { kind: "sandbox", ref: next.url.replace(/^sandbox:\/\//, "").slice(0, 300) } };
    return failed(next.message ?? job.error);
  };

  for (const id of ids) {
    const s = await follow(id, 0);
    if (s) out.set(id, s);
  }
  return out;
}

/** The cut with the jobs it waits on filled in, saved when one of them settled; the same row when none did. */
export async function settleCut(db: Db, cut: CutRow, now = new Date()): Promise<CutRow> {
  const ids = pendingJobs(readTimeline(cut.timeline));
  if (!ids.length) return cut;
  const done = await settledJobs(db, cut.spaceId, ids, now);
  if (!done.size) return cut;
  return changeCut(db, cut.id, (fresh) => ({ timeline: fillJobs(fresh, done) }));
}

