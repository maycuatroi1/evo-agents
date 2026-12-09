import { timingSafeEqual } from "node:crypto";
import { PutObjectCommand } from "@aws-sdk/client-s3";
import type { AGUIEvent } from "@ag-ui/core";
import { and, eq, inArray, isNull, sql } from "drizzle-orm";
import type { Db } from "@/db/client";
import { assets, connectorJobs } from "@/db/schema";
import { pgThreadStore, threadOf } from "../agui/store";
import { objectKey, type BucketOf } from "../dam/s3";
import type { EachOrg } from "../tenant/each";
import type { HubCall, Inspection } from "../dlp";
import { ADAPTERS } from "./adapters";
import type { GenerateRequest, Http, Output, Step } from "./adapters/types";
import { DATA_LEVELS, adapterConnector, type DataLevel } from "./registry";
import { governedCall, progressEvent, type KeySource, type ServiceDeps } from "./service";
import { lockedAssetsOf } from "../rules/store";
import { GENERATED_RIGHTS, type Provenance } from "../assets/rights";
import { madeAssetFields, unusableAssets } from "../assets/store";
import { pgBudgetGate } from "../budgets/store";
import { OPEN, pgConnectorStore, tokenHash } from "./store";

// The long jobs: video and long voice. A worker in each replica claims the jobs that are due (FOR UPDATE SKIP LOCKED,
// with a lease, so two replicas never poll one job at once), asks the provider, and on the answer puts the media
// in the bucket as assets of the space, ends the call with its cost and tells the campaign's thread. A provider's
// callback lands on /api/webhooks/connectors/{job} with the job's token: it only moves the job's next poll to now, the
// result is always read from the provider's API with the key, never from the callback's body. Every write of a
// worker holds its claim's lease token, so a claim that ran out cannot end the job a second time. A job that fails
// for good, or runs past its deadline, falls back to the route's other model, with the inspection the call already had,
// and keeps where the work went on (`next`), so what waited on the failed job can follow it.

/** The largest download of each kind of media. */
export const MAX_MEDIA: Record<"image" | "audio" | "video", number> = { image: 64 * 1024 ** 2, audio: 256 * 1024 ** 2, video: 512 * 1024 ** 2 };
const LEASE_S = 90;
/** The lease while a result is downloaded and stored: long enough for the largest video. */
const INGEST_LEASE_S = 15 * 60;
const MAX_ATTEMPTS = 120;
/** A job the provider has not finished after this long fails, and falls back. */
export const MAX_JOB_AGE_MS = 3 * 60 * 60 * 1000;
/** A job still without a provider handle after this long was never submitted (a crash in between): it fails. */
const ORPHAN_AFTER = "10 minutes";

const kindOf = (contentType: string): keyof typeof MAX_MEDIA | null => {
  const major = contentType.split("/")[0];
  return major === "image" || major === "audio" || major === "video" ? major : null;
};

/** A host the app must never fetch for a provider: a loopback, private or link-local address, or a bare name. */
export function privateHost(hostname: string): boolean {
  const h = hostname.replace(/^\[|\]$/g, "").toLowerCase();
  if (h === "localhost" || h.endsWith(".localhost") || h.endsWith(".internal") || h.endsWith(".local") || (!h.includes(".") && !h.includes(":"))) return true;
  const v4 = h.match(/^(\d+)\.(\d+)\.(\d+)\.(\d+)$/);
  if (v4) {
    const [a, b] = [Number(v4[1]), Number(v4[2])];
    return a === 0 || a === 10 || a === 127 || (a === 169 && b === 254) || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || (a === 100 && b >= 64 && b <= 127) || a >= 224;
  }
  if (h.includes(":")) return h === "::" || h === "::1" || h.startsWith("fc") || h.startsWith("fd") || h.startsWith("fe80") || h.startsWith("::ffff:");
  return false;
}

const EXT: Record<string, string> = { "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/svg+xml": "svg", "video/mp4": "mp4", "audio/mpeg": "mp3", "audio/wav": "wav" };

/** Download a provider's media: https only, never a private address, redirects followed by hand onto the same,
 * capped in size by the kind of media expected, and of that kind. */
export async function fetchMedia(http: Http, url: string, headers: Record<string, string> = {}, expected = "video/mp4"): Promise<{ bytes: Uint8Array; contentType: string }> {
  const kind = kindOf(expected) ?? "image";
  const max = MAX_MEDIA[kind];
  let at = url;
  for (let hop = 0; hop < 4; hop++) {
    const u = new URL(at);
    if (u.protocol !== "https:") throw new Error("media URL is not https");
    if (privateHost(u.hostname)) throw new Error("media URL is on a private address");
    // A key header goes to the first host only, never to where it redirects.
    const res = await http(at, { headers: hop === 0 ? headers : {}, redirect: "manual" });
    if (res.status >= 300 && res.status < 400 && res.headers.get("location")) {
      at = new URL(res.headers.get("location")!, at).toString();
      continue;
    }
    if (!res.ok) throw new Error(`the media download answered ${res.status}`);
    const contentType = (res.headers.get("content-type") ?? "application/octet-stream").split(";")[0]!.trim();
    const got = kindOf(contentType);
    if (got && got !== kind) throw new Error(`the media is ${got}, not ${kind}`);
    if (!got && !/^(application|binary)\/octet-stream$/.test(contentType)) throw new Error("the media is not image, audio or video");
    const size = Number(res.headers.get("content-length") ?? 0);
    if (size > max) throw new Error("the media is too large");
    const bytes = new Uint8Array(await res.arrayBuffer());
    if (bytes.byteLength > max) throw new Error("the media is too large");
    return { bytes, contentType };
  }
  throw new Error("too many redirects");
}

/** Put outputs in the media bucket, straight from the provider, as ready assets of the space. */
export function ingestInto(db: Db, bucket: BucketOf, http: Http) {
  return async (outputs: Output[], into: { spaceId: string; memberId: string; name: string; provenance?: Provenance }): Promise<string[]> => {
    const ids: string[] = [];
    for (const [i, out] of outputs.entries()) {
      const media = out.kind === "bytes" ? { bytes: out.bytes, contentType: out.contentType } : await fetchMedia(http, out.url, out.headers, out.contentType);
      const contentType = media.contentType === "application/octet-stream" || media.contentType === "binary/octet-stream" ? out.contentType : media.contentType;
      const name = `${into.name}-${i + 1}.${EXT[contentType] ?? "bin"}`;
      const id = crypto.randomUUID();
      const key = objectKey(into.spaceId, id, name);
      const b = await bucket();
      await b.s3.send(new PutObjectCommand({ Bucket: b.bucket, Key: key, Body: media.bytes, ContentType: contentType }));
      await db.insert(assets).values({ id, spaceId: into.spaceId, objectKey: key, name, contentType, size: media.bytes.byteLength, status: "ready", createdBy: into.memberId, ...madeAssetFields("generated", GENERATED_RIGHTS, into.provenance ?? null) });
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

export function serviceDeps(db: Db, bucket: BucketOf, hub: HubCall | null, http: Http = fetch): ServiceDeps {
  const emit = emitInto(db);
  return {
    store: pgConnectorStore(db),
    hub,
    http,
    adapters: ADAPTERS,
    ingest: ingestInto(db, bucket, http),
    emit,
    lockedAssets: (spaceId) => lockedAssetsOf(db, spaceId),
    unusableAssets: (spaceId, ids, use) => unusableAssets(db, spaceId, ids, new Date(), use),
    budgets: pgBudgetGate(db, emit),
  };
}

type JobRow = typeof connectorJobs.$inferSelect;

interface StoredRequest extends GenerateRequest {
  slot?: string | null;
  level?: string;
  login?: string;
  dlp?: { mode: Inspection["mode"]; findings: Inspection["findings"] };
  provenance?: Provenance;
  source?: KeySource;
}

const requestOf = (job: JobRow): GenerateRequest => {
  const r = job.request as unknown as StoredRequest;
  return { model: job.model, prompt: r.prompt, aspectRatio: r.aspectRatio, durationS: r.durationS, voice: r.voice, imageUrl: r.imageUrl };
};

/** Wait longer the longer a job runs: 5 s, then up to 30 s. */
export const nextDelayS = (attempts: number) => Math.min(30, 5 + attempts * 2);

/** Claim up to `n` due jobs for this replica, each with a new lease token. Two at a time: a result is held in memory
 * while it goes to the bucket. */
export async function claimDue(db: Db, n = 2): Promise<JobRow[]> {
  const rows = await db.execute(sql`
    update connector_jobs set lease_until = now() + make_interval(secs => ${LEASE_S}), lease_token = gen_random_uuid(), attempts = attempts + 1, updated_at = now()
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

/** The jobs whose claim this still is: the job is not ended and no other worker claimed it since. */
const held = (job: JobRow) => and(eq(connectorJobs.id, job.id), OPEN, job.leaseToken ? eq(connectorJobs.leaseToken, job.leaseToken) : isNull(connectorJobs.leaseToken));

/** Jobs that never got a provider handle (the replica stopped between queueing and submitting): failed, with their
 * pending call, so its estimate stops counting toward the month's caps. */
export async function sweepOrphans(db: Db): Promise<number> {
  const rows = await db.execute(sql`
    with orphan as (
      update connector_jobs set status = 'failed', error = 'the job was never submitted', lease_until = null, lease_token = null, updated_at = now()
      where status = 'queued' and handle is null and created_at < now() - ${ORPHAN_AFTER}::interval
      returning call_id
    )
    update connector_calls set status = 'error', reason = 'error', message = 'the job was never submitted', cost_usd = 0
    where id in (select call_id from orphan) and status = 'pending'
    returning id`);
  return rows.rows.length;
}

/** What one answer of the provider does to the job. Every write holds the claim: when another worker has the job
 * now, or it ended meanwhile, nothing here changes it. */
export async function applyStep(deps: ServiceDeps, db: Db, job: JobRow, step: Step): Promise<void> {
  const c = adapterConnector(job.connector);
  const now = (deps.now ?? (() => new Date()))().getTime();
  const tell = (value: Parameters<typeof progressEvent>[0]) => (job.campaignId ? deps.emit(job.campaignId, [progressEvent(value, now)]) : Promise.resolve());
  const durationMs = now - job.createdAt.getTime();
  const late = durationMs > MAX_JOB_AGE_MS;
  if (step.state === "pending" && !late) {
    const [kept] = await db
      .update(connectorJobs)
      .set({ status: "running", progress: step.progress ?? job.progress, leaseUntil: null, leaseToken: null, nextPollAt: sql`now() + make_interval(secs => ${nextDelayS(job.attempts)})`, updatedAt: sql`now()` })
      .where(held(job))
      .returning({ id: connectorJobs.id });
    if (kept && step.progress !== null && step.progress !== job.progress) {
      await tell({ job: job.id, connector: job.connector, model: job.model, status: "running", progress: step.progress });
    }
    return;
  }
  if (step.state === "pending") step = { state: "failed", error: `the provider did not finish within ${MAX_JOB_AGE_MS / 3_600_000} hours`, retryable: false };
  if (step.state === "done" && !job.createdBy) step = { state: "failed", error: "the member who started the job was removed", retryable: false };
  if (step.state === "done") {
    // Hold the job for the download: a claim that runs out meanwhile would let another worker store it again.
    const [mine] = await db
      .update(connectorJobs)
      .set({ leaseUntil: sql`now() + make_interval(secs => ${INGEST_LEASE_S})`, updatedAt: sql`now()` })
      .where(held(job))
      .returning({ id: connectorJobs.id });
    if (!mine) return;
    let assetIds: string[] | null = null;
    try {
      const made = (job.request as unknown as StoredRequest).provenance;
      assetIds = await deps.ingest(step.outputs, { spaceId: job.spaceId, memberId: job.createdBy!, name: `${job.connector}-${job.model}`.replace(/[^A-Za-z0-9._-]+/g, "_"), provenance: made ? { ...made, callId: job.callId } : undefined });
    } catch (e) {
      step = { state: "failed", error: e instanceof Error ? e.message.slice(0, 160) : "the media could not be stored", retryable: true };
    }
    if (assetIds) {
      const ended = await deps.store.settle(job.callId, job.id, { status: "ok", costUsd: step.state === "done" ? step.usage.costUsd : 0, durationMs, reason: null, message: null, assetIds }, job.leaseToken);
      if (!ended) {
        // Not this claim's job any more: the media it stored is not the job's result.
        if (assetIds.length) await db.delete(assets).where(inArray(assets.id, assetIds));
        return;
      }
      await tell({ job: job.id, connector: job.connector, model: job.model, status: "done", progress: 1, assets: assetIds });
      // The job's cost is known now: the thresholds it made a budget reach.
      const r = job.request as unknown as StoredRequest;
      await deps.budgets
        ?.spent({ spaceId: job.spaceId, campaignId: job.campaignId, login: r.login ?? null, connector: job.connector, agent: r.slot ?? null })
        .catch((e) => console.error("budget alert", e));
      return;
    }
  }
  if (step.state !== "failed") return;
  if (step.retryable && job.attempts < MAX_ATTEMPTS && !late) {
    await db
      .update(connectorJobs)
      .set({ leaseUntil: null, leaseToken: null, error: step.error, nextPollAt: sql`now() + make_interval(secs => ${nextDelayS(job.attempts) * 2})`, updatedAt: sql`now()` })
      .where(held(job));
    return;
  }
  const error = step.error;
  if (!(await deps.store.settle(job.callId, job.id, { status: "error", costUsd: 0, durationMs, reason: "error", message: error }, job.leaseToken))) return;
  await tell({ job: job.id, connector: job.connector, model: job.model, status: "failed", progress: null, error });
  const stored = job.request as unknown as StoredRequest;
  if (!stored.slot || !c || !job.createdBy) return;
  // Said before the fallback runs: what waits on this job keeps waiting instead of reading it as the end.
  await db
    .update(connectorJobs)
    .set({ request: sql`${connectorJobs.request} || ${JSON.stringify({ fallingBack: true })}::jsonb` })
    .where(eq(connectorJobs.id, job.id));
  const level = (DATA_LEVELS as readonly string[]).includes(stored.level ?? "") ? (stored.level as DataLevel) : "internal";
  const req = requestOf(job);
  const next = await governedCall(deps, {
    slot: stored.slot,
    spaceId: job.spaceId,
    hubProject: null,
    campaignId: job.campaignId,
    prompt: req.prompt,
    level,
    request: { aspectRatio: req.aspectRatio, durationS: req.durationS, voice: req.voice, imageUrl: req.imageUrl },
    login: stored.login ?? "worker",
    memberId: job.createdBy,
    origin: { flow: stored.provenance?.flow ?? null, node: stored.provenance?.node ?? null },
    // The text was inspected by the project's policy when the call was made: the fallback sends the same text.
    inspected: { mode: stored.dlp?.mode ?? "redact", blocked: false, text: req.prompt, findings: stored.dlp?.findings ?? [] } as Inspection,
    failed: { target: { connector: job.connector, model: job.model }, reason: "error", message: error },
  });
  // Where the work went on: what waits on this job (a shot of the Video cut) follows it to the fallback's job or result.
  const after: FallbackNext =
    next.status === "blocked" || next.status === "refused"
      ? { status: next.status, jobId: null, connector: null, mode: null, assetIds: [], url: null, message: next.status === "refused" ? next.message.slice(0, 300) : "blocked by the DLP policy" }
      : { status: next.status, jobId: next.jobId, connector: next.target.connector, mode: next.mode, assetIds: next.assetIds, url: next.url, message: null };
  await db
    .update(connectorJobs)
    .set({ request: sql`${connectorJobs.request} || ${JSON.stringify({ next: after })}::jsonb` })
    .where(eq(connectorJobs.id, job.id));
}

/** What a failed job's fallback did, kept on the failed job's request as `next`. */
export interface FallbackNext {
  status: "ok" | "sandbox" | "pending" | "blocked" | "refused";
  jobId: string | null;
  connector: string | null;
  mode: "live" | "sandbox" | null;
  assetIds: string[];
  url: string | null;
  message: string | null;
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
  const credentials = await deps.store.credentials(c.id, (job.request as unknown as StoredRequest).source ?? "org");
  if (!credentials) {
    await applyStep(deps, db, job, { state: "failed", error: `${c.name}'s key was removed or does not open`, retryable: false });
    return;
  }
  await applyStep(deps, db, job, await adapter.poll(job.handle, requestOf(job), { credentials, http: deps.http }));
}

/** A provider's callback: the job's token must match, and a body naming another provider job is not this job's news.
 * The body is never applied: a callback only makes the job due now, and the worker reads the result from the
 * provider's API with the key. A token seen in a log can then make the app ask the provider early, nothing more. */
export async function applyWebhook(deps: ServiceDeps, db: Db, jobId: string, token: string, body: unknown): Promise<"queued" | "ignored" | "denied"> {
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
  await db.update(connectorJobs).set({ nextPollAt: sql`now()` }).where(and(eq(connectorJobs.id, jobId), OPEN));
  return "queued";
}

/** One round of the worker: end the orphans, poll what is due. */
export async function runDue(deps: ServiceDeps, db: Db): Promise<number> {
  await sweepOrphans(db);
  const jobs = await claimDue(db);
  for (const job of jobs) {
    try {
      await pollJob(deps, db, job);
    } catch {
      // The lease runs out and another round tries again; the reason stays out of the log, it may quote a provider.
      await db.update(connectorJobs).set({ leaseUntil: null, leaseToken: null, nextPollAt: sql`now() + interval '30 seconds'` }).where(held(job));
    }
  }
  return jobs.length;
}

const g = globalThis as unknown as { __wsConnectorWorker?: ReturnType<typeof setInterval> };

/** Start this replica's worker once; each round serves every organization `each` lists, in its own context. */
export function startWorker(db: () => Db, bucket: BucketOf, each: EachOrg, everyMs = 5000): void {
  if (g.__wsConnectorWorker) return;
  let busy = false;
  g.__wsConnectorWorker = setInterval(() => {
    if (busy) return;
    busy = true;
    each(async () => {
      const d = db();
      await runDue(serviceDeps(d, bucket, null), d);
    })
      .catch(() => undefined)
      .finally(() => {
        busy = false;
      });
  }, everyMs);
  g.__wsConnectorWorker.unref?.();
}
