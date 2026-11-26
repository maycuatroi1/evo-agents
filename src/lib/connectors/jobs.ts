import { timingSafeEqual } from "node:crypto";
import { PutObjectCommand } from "@aws-sdk/client-s3";
import type { AGUIEvent } from "@ag-ui/core";
import { and, eq, inArray, sql } from "drizzle-orm";
import type { Db } from "@/db/client";
import { assets, connectorJobs } from "@/db/schema";
import { pgThreadStore, threadOf } from "../agui/store";
import { objectKey, type Bucket } from "../dam/s3";
import type { HubCall, Inspection } from "../dlp";
import { ADAPTERS } from "./adapters";
import type { GenerateRequest, Http, Output, Step } from "./adapters/types";
import { DATA_LEVELS, adapterConnector, type DataLevel } from "./registry";
import { governedCall, progressEvent, type ServiceDeps } from "./service";
import { pgConnectorStore, tokenHash } from "./store";

// The long jobs: video and long voice. A worker in each replica claims the jobs that are due (FOR UPDATE SKIP LOCKED,
// with a lease, so two replicas never poll one job at once), asks the provider, and on the answer puts the media
// in the bucket as assets of the space, ends the call with its cost and tells the campaign's thread. A provider's
// callback lands on /api/webhooks/connectors/{job} with the job's token and is applied the same way. A job that
// fails for good falls back to the route's other model, with the inspection the call already had.

export const MAX_MEDIA = 1024 ** 3;
const LEASE_S = 90;
const MAX_ATTEMPTS = 120;

const EXT: Record<string, string> = { "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "video/mp4": "mp4", "audio/mpeg": "mp3", "audio/wav": "wav" };

/** Download a provider's media: https only, redirects followed by hand onto https only, capped in size. */
export async function fetchMedia(http: Http, url: string, headers: Record<string, string> = {}): Promise<{ bytes: Uint8Array; contentType: string }> {
  let at = url;
  for (let hop = 0; hop < 4; hop++) {
    if (new URL(at).protocol !== "https:") throw new Error("media URL is not https");
    // A key header goes to the first host only, never to where it redirects.
    const res = await http(at, { headers: hop === 0 ? headers : {}, redirect: "manual" });
    if (res.status >= 300 && res.status < 400 && res.headers.get("location")) {
      at = new URL(res.headers.get("location")!, at).toString();
      continue;
    }
    if (!res.ok) throw new Error(`the media download answered ${res.status}`);
    const size = Number(res.headers.get("content-length") ?? 0);
    if (size > MAX_MEDIA) throw new Error("the media is too large");
    const bytes = new Uint8Array(await res.arrayBuffer());
    if (bytes.byteLength > MAX_MEDIA) throw new Error("the media is too large");
    return { bytes, contentType: (res.headers.get("content-type") ?? "application/octet-stream").split(";")[0]!.trim() };
  }
  throw new Error("too many redirects");
}

/** Put outputs in the media bucket, straight from the provider, as ready assets of the space. */
export function ingestInto(db: Db, bucket: () => Bucket, http: Http) {
  return async (outputs: Output[], into: { spaceId: string; memberId: string; name: string }): Promise<string[]> => {
    const ids: string[] = [];
    for (const [i, out] of outputs.entries()) {
      const media = out.kind === "bytes" ? { bytes: out.bytes, contentType: out.contentType } : await fetchMedia(http, out.url, out.headers);
      const contentType = media.contentType === "application/octet-stream" || media.contentType === "binary/octet-stream" ? out.contentType : media.contentType;
      const name = `${into.name}-${i + 1}.${EXT[contentType] ?? "bin"}`;
      const id = crypto.randomUUID();
      const key = objectKey(into.spaceId, id, name);
      const b = bucket();
      await b.s3.send(new PutObjectCommand({ Bucket: b.bucket, Key: key, Body: media.bytes, ContentType: contentType }));
      await db.insert(assets).values({ id, spaceId: into.spaceId, objectKey: key, name, contentType, size: media.bytes.byteLength, status: "ready", createdBy: into.memberId });
      ids.push(id);
    }
    return ids;
  };
}

/** Append events to the campaign's thread, when it has one: its AG-UI stream carries them to every viewer. */
export function emitInto(db: Db) {
  return async (campaignId: string, events: AGUIEvent[]) => {
    const thread = await threadOf(db, campaignId);
    if (!thread) return;
    await pgThreadStore(db, thread.id).write(() => ({ events: events.map((event) => ({ event })), result: null }));
  };
}

export function serviceDeps(db: Db, bucket: () => Bucket, hub: HubCall | null, http: Http = fetch): ServiceDeps {
  return { store: pgConnectorStore(db), hub, http, adapters: ADAPTERS, ingest: ingestInto(db, bucket, http), emit: emitInto(db) };
}

type JobRow = typeof connectorJobs.$inferSelect;

interface StoredRequest extends GenerateRequest {
  slot?: string | null;
  level?: string;
  login?: string;
  dlp?: { mode: Inspection["mode"]; findings: Inspection["findings"] };
}

const requestOf = (job: JobRow): GenerateRequest => {
  const r = job.request as unknown as StoredRequest;
  return { model: job.model, prompt: r.prompt, aspectRatio: r.aspectRatio, durationS: r.durationS, voice: r.voice, imageUrl: r.imageUrl };
};

/** Wait longer the longer a job runs: 5 s, then up to 30 s. */
export const nextDelayS = (attempts: number) => Math.min(30, 5 + attempts * 2);

/** Claim up to `n` due jobs for this replica. */
export async function claimDue(db: Db, n = 4): Promise<JobRow[]> {
  const rows = await db.execute(sql`
    update connector_jobs set lease_until = now() + make_interval(secs => ${LEASE_S}), attempts = attempts + 1, updated_at = now()
    where id in (
      select id from connector_jobs
      where status in ('queued', 'running') and handle is not null and next_poll_at <= now()
        and (lease_until is null or lease_until < now())
      order by next_poll_at limit ${n} for update skip locked
    )
    returning id`);
  const ids = (rows.rows as { id: string }[]).map((r) => r.id);
  if (!ids.length) return [];
  return db.select().from(connectorJobs).where(inArray(connectorJobs.id, ids));
}

/** Claim one job for a callback; null when another replica holds it now. */
async function claimOne(db: Db, id: string): Promise<JobRow | null> {
  const [row] = await db
    .update(connectorJobs)
    .set({ leaseUntil: sql`now() + make_interval(secs => ${LEASE_S})`, updatedAt: sql`now()` })
    .where(and(eq(connectorJobs.id, id), sql`${connectorJobs.status} in ('queued', 'running')`, sql`(${connectorJobs.leaseUntil} is null or ${connectorJobs.leaseUntil} < now())`))
    .returning();
  return row ?? null;
}

/** What one answer of the provider does to the job. */
export async function applyStep(deps: ServiceDeps, db: Db, job: JobRow, step: Step): Promise<void> {
  const c = adapterConnector(job.connector);
  const now = Date.now();
  const tell = (value: Parameters<typeof progressEvent>[0]) => (job.campaignId ? deps.emit(job.campaignId, [progressEvent(value, now)]) : Promise.resolve());
  if (step.state === "pending") {
    await db
      .update(connectorJobs)
      .set({ status: "running", progress: step.progress ?? job.progress, leaseUntil: null, nextPollAt: sql`now() + make_interval(secs => ${nextDelayS(job.attempts)})`, updatedAt: sql`now()` })
      .where(eq(connectorJobs.id, job.id));
    if (step.progress !== null && step.progress !== job.progress) {
      await tell({ job: job.id, connector: job.connector, model: job.model, status: "running", progress: step.progress });
    }
    return;
  }
  const durationMs = now - job.createdAt.getTime();
  if (step.state === "done") {
    try {
      const assetIds = await deps.ingest(step.outputs, { spaceId: job.spaceId, memberId: job.createdBy, name: `${job.connector}-${job.model}`.replace(/[^A-Za-z0-9._-]+/g, "_") });
      await deps.store.settle(job.callId, job.id, { status: "ok", costUsd: step.usage.costUsd, durationMs, reason: null, message: null, assetIds });
      await tell({ job: job.id, connector: job.connector, model: job.model, status: "done", progress: 1, assets: assetIds });
      return;
    } catch (e) {
      step = { state: "failed", error: e instanceof Error ? e.message.slice(0, 160) : "the media could not be stored", retryable: true };
    }
  }
  if (step.retryable && job.attempts < MAX_ATTEMPTS) {
    await db
      .update(connectorJobs)
      .set({ leaseUntil: null, error: step.error, nextPollAt: sql`now() + make_interval(secs => ${nextDelayS(job.attempts) * 2})`, updatedAt: sql`now()` })
      .where(eq(connectorJobs.id, job.id));
    return;
  }
  await deps.store.settle(job.callId, job.id, { status: "error", costUsd: 0, durationMs, reason: "error", message: step.error });
  await tell({ job: job.id, connector: job.connector, model: job.model, status: "failed", progress: null, error: step.error });
  const stored = job.request as unknown as StoredRequest;
  if (!stored.slot || !c) return;
  const level = (DATA_LEVELS as readonly string[]).includes(stored.level ?? "") ? (stored.level as DataLevel) : "internal";
  const req = requestOf(job);
  await governedCall(deps, {
    slot: stored.slot,
    spaceId: job.spaceId,
    hubProject: null,
    campaignId: job.campaignId,
    prompt: req.prompt,
    level,
    request: { aspectRatio: req.aspectRatio, durationS: req.durationS, voice: req.voice, imageUrl: req.imageUrl },
    login: stored.login ?? "worker",
    memberId: job.createdBy,
    // The text was inspected by the project's policy when the call was made: the fallback sends the same text.
    inspected: { mode: stored.dlp?.mode ?? "redact", blocked: false, text: req.prompt, findings: stored.dlp?.findings ?? [] } as Inspection,
    failed: { target: { connector: job.connector, model: job.model }, reason: "error", message: step.error },
  });
}

/** Poll one claimed job. */
export async function pollJob(deps: ServiceDeps, db: Db, job: JobRow): Promise<void> {
  const c = adapterConnector(job.connector);
  const model = c?.models.find((m) => m.id === job.model);
  const adapter = model ? deps.adapters[model.adapter] : undefined;
  if (!c || !adapter?.poll || !job.handle) {
    await applyStep(deps, db, job, { state: "failed", error: "this job cannot be polled", retryable: false });
    return;
  }
  const credentials = await deps.store.credentials(c.id);
  if (!credentials) {
    await applyStep(deps, db, job, { state: "failed", error: `${c.name}'s key was removed or does not open`, retryable: false });
    return;
  }
  await applyStep(deps, db, job, await adapter.poll(job.handle, requestOf(job), { credentials, http: deps.http }));
}

/** A provider's callback: the job's token must match; the body is read by the job's adapter. */
export async function applyWebhook(deps: ServiceDeps, db: Db, jobId: string, token: string, body: unknown): Promise<"applied" | "queued" | "ignored" | "denied"> {
  const [job] = await db.select().from(connectorJobs).where(eq(connectorJobs.id, jobId));
  if (!job?.webhookTokenHash) return "denied";
  const a = Buffer.from(tokenHash(token), "hex");
  const b = Buffer.from(job.webhookTokenHash, "hex");
  if (a.length !== b.length || !timingSafeEqual(a, b)) return "denied";
  if (job.status !== "queued" && job.status !== "running") return "ignored";
  const model = adapterConnector(job.connector)?.models.find((m) => m.id === job.model);
  const adapter = model ? deps.adapters[model.adapter] : undefined;
  const read = adapter?.webhook?.(body, requestOf(job));
  if (!read || (job.handle && read.handle && !job.handle.includes(read.handle))) return "ignored";
  if (read.step.state === "pending") return "ignored";
  const claimed = await claimOne(db, jobId);
  if (!claimed) {
    // Another replica polls it now: ask again soon instead.
    await db.update(connectorJobs).set({ nextPollAt: sql`now()` }).where(eq(connectorJobs.id, jobId));
    return "queued";
  }
  await applyStep(deps, db, claimed, read.step);
  return "applied";
}

/** One round of the worker: poll what is due. */
export async function runDue(deps: ServiceDeps, db: Db): Promise<number> {
  const jobs = await claimDue(db);
  for (const job of jobs) {
    try {
      await pollJob(deps, db, job);
    } catch {
      // The lease runs out and another round tries again; the reason stays out of the log, it may quote a provider.
      await db.update(connectorJobs).set({ leaseUntil: null, nextPollAt: sql`now() + interval '30 seconds'` }).where(eq(connectorJobs.id, job.id));
    }
  }
  return jobs.length;
}

const g = globalThis as unknown as { __wsConnectorWorker?: ReturnType<typeof setInterval> };

/** Start this replica's worker once. */
export function startWorker(db: () => Db, bucket: () => Bucket, everyMs = 5000): void {
  if (g.__wsConnectorWorker) return;
  let busy = false;
  g.__wsConnectorWorker = setInterval(() => {
    if (busy) return;
    busy = true;
    const d = db();
    runDue(serviceDeps(d, bucket, null), d)
      .catch(() => undefined)
      .finally(() => {
        busy = false;
      });
  }, everyMs);
  g.__wsConnectorWorker.unref?.();
}
