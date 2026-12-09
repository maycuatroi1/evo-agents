import { HeadObjectCommand, PutObjectCommand } from "@aws-sdk/client-s3";
import { getSignedUrl } from "@aws-sdk/s3-request-presigner";
import { and, desc, eq, inArray } from "drizzle-orm";
import type { Db } from "@/db/client";
import { assets, renderJobs } from "@/db/schema";
import { config } from "../config";
import { bucket as appBucket, orgBucket } from "../dam/bucket";
import { objectKey, presignDownload, type Bucket } from "../dam/s3";
import { activeRules } from "../rules/store";
import { currentOrg, currentOrgSlug } from "../tenant/request";
import { checkCutRights } from "../video/review";
import { FRAME_SIZE, captions, currentVersion, layout, placedVoice, readTimeline, type Aspect, type Media, type Timeline } from "../video/timeline";
import type { JobStatus, JobView, RenderShot, RenderSpec, RenderVoice } from "./engine";

// The app's side of an MP4 export. It writes the spec (presigned GETs of the clips, a presigned PUT for the result),
// hands it to the render service and keeps the job's row; the MP4 becomes a new asset of the space the moment the
// service says it is in the bucket. The app moves no media byte: it signs addresses and reads the object's size.

/** An address of an image: its path ends in an image extension (the signature is in the query, not the path). */
export function isStillUrl(url: string): boolean {
  try {
    return /\.(png|jpe?g|webp)$/i.test(new URL(url).pathname);
  } catch {
    return false;
  }
}

export type MediaUrl = (m: Media) => Promise<string | null>;

export const END_CARD_MS = 2500;
export const END_CARD_COLOR = "#FFFFFF";

/** The spec of a cut: shots with a clip are read from their address, a sandbox shot is its colour stand-in; a voice
 * line or a music bed without a playable address is left out (sandbox audio has nothing to play). With a logo, the
 * cut closes on an end card that shows it. */
export async function buildSpec(input: {
  id: string;
  timeline: Timeline;
  aspect: Aspect;
  outputUrl: string;
  mediaUrl: MediaUrl;
  endCard?: { logoUrl: string; durationMs?: number; color?: string } | null;
}): Promise<RenderSpec> {
  const t = input.timeline;
  const placed = layout(t);
  if (!placed.length) throw new Error("the cut has no shot");
  const caps = new Map(captions(t).map((c) => [c.shotId, c.text]));
  const shots: RenderShot[] = [];
  for (const s of placed) {
    const v = currentVersion(s);
    const url = await input.mediaUrl(v.media);
    const shot: RenderShot = { durationMs: s.durationMs, source: url ? { url } : { color: s.tone }, caption: caps.get(s.id) ?? "" };
    if (url && isStillUrl(url)) shot.still = true;
    shots.push(shot);
  }
  const voice: RenderVoice[] = [];
  for (const v of placedVoice(t)) {
    const url = await input.mediaUrl(v.media);
    if (url) voice.push({ url, startMs: v.startMs, durationMs: v.endMs - v.startMs });
  }
  const musicUrl = t.music.media ? await input.mediaUrl(t.music.media) : null;
  const size = FRAME_SIZE[input.aspect];
  const spec: RenderSpec = {
    id: input.id,
    width: size.width,
    height: size.height,
    shots,
    voice,
    music: musicUrl ? { url: musicUrl, gainDb: t.music.gainDb, duckDb: t.music.duckDb, rampMs: t.music.rampMs } : null,
    output: { url: input.outputUrl },
  };
  if (input.endCard) {
    spec.endCard = { logoUrl: input.endCard.logoUrl, durationMs: input.endCard.durationMs ?? END_CARD_MS, color: input.endCard.color ?? END_CARD_COLOR };
  }
  return spec;
}

/** The master file of the space's active logo lock the render service can read: the first ready PNG, JPEG or WebP the
 * lock holds. None when the space has locked no logo. */
export async function lockedLogoOf(db: Db, spaceId: string): Promise<{ assetId: string; objectKey: string } | null> {
  const ids = (await activeRules(db, spaceId)).filter((r) => r.subtype === "logo").flatMap((r) => r.assetIds);
  if (!ids.length) return null;
  const rows = await db
    .select({ id: assets.id, key: assets.objectKey, type: assets.contentType })
    .from(assets)
    .where(and(inArray(assets.id, ids), eq(assets.spaceId, spaceId), eq(assets.status, "ready")));
  const found = ids.map((id) => rows.find((r) => r.id === id)).find((r) => r && /^image\/(png|jpeg|webp)$/.test(r.type));
  return found ? { assetId: found.id, objectKey: found.key } : null;
}

// ---- the service ----------------------------------------------------------------------------------------------------

export class RenderUnavailable extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export interface RenderClient {
  submit(spec: RenderSpec): Promise<JobView>;
  /** The service's view of a job; null when it does not know it (it restarted). */
  status(id: string): Promise<JobView | null>;
}

export function renderClient(cfg: { url: string; token: string }, fetchImpl: typeof fetch = fetch): RenderClient {
  const headers = { Authorization: `Bearer ${cfg.token}`, "Content-Type": "application/json" };
  const call = async (path: string, init: RequestInit) => {
    try {
      return await fetchImpl(`${cfg.url}${path}`, { ...init, headers, cache: "no-store", signal: AbortSignal.timeout(10_000) });
    } catch {
      throw new RenderUnavailable(503, "the render service does not answer");
    }
  };
  return {
    async submit(spec) {
      const res = await call("/jobs", { method: "POST", body: JSON.stringify(spec) });
      if (res.status === 429) throw new RenderUnavailable(429, "the render queue is full: export again in a minute");
      if (res.status === 400) throw new RenderUnavailable(422, `the render service refused the cut: ${((await res.json().catch(() => ({}))) as { error?: string }).error ?? "bad spec"}`);
      if (!res.ok) throw new RenderUnavailable(503, `the render service answered ${res.status}`);
      return ((await res.json()) as { job: JobView }).job;
    },
    async status(id) {
      const res = await call(`/jobs/${encodeURIComponent(id)}`, { method: "GET" });
      if (res.status === 404) return null;
      if (!res.ok) throw new RenderUnavailable(503, `the render service answered ${res.status}`);
      return ((await res.json()) as { job: JobView }).job;
    },
  };
}

// ---- job state ------------------------------------------------------------------------------------------------------

export interface JobRow {
  status: JobStatus;
  progress: number;
}

const ORDER: Record<JobStatus, number> = { queued: 0, running: 1, done: 2, failed: 2 };

/** What a report from the service changes on a job's row: never back from a later status, never down in progress,
 * nothing after it finished. A late or repeated callback changes nothing. */
export function nextJobState(row: JobRow, view: Pick<JobView, "status" | "progress">): JobRow | null {
  if (row.status === "done" || row.status === "failed") return null;
  if (ORDER[view.status] < ORDER[row.status]) return null;
  const progress = view.status === "done" ? 100 : Math.max(row.progress, Math.min(99, Math.max(0, Math.floor(view.progress))));
  if (view.status === row.status && progress === row.progress) return null;
  return { status: view.status, progress };
}

/** A bucket client that signs addresses for the render service's network (the bucket may face browsers on another),
 * on the organization's own bucket. */
export async function renderBucket(): Promise<Bucket> {
  const cfg = config();
  return orgBucket(await currentOrg(), cfg.render?.bucketEndpoint ?? cfg.s3.endpoint);
}

// The render service is one for every organization and reports on one callback address, the app's internal one: a
// job's id on the service carries its organization, <org>--<job id>, so the callback knows whose database to apply
// the report to. Outside an organization (the tests) it is the job's id alone.
const SPEC_ID = /^(?:([a-z][a-z0-9-]{1,35})--)?([0-9a-f-]{36})$/;

/** The id the render service knows a job by. */
export async function renderSpecId(jobId: string): Promise<string> {
  const org = await currentOrgSlug();
  return org ? `${org}--${jobId}` : jobId;
}

/** The organization and the job a render service's id names; null for an id the app did not make. */
export function parseSpecId(id: string): { org: string | null; jobId: string } | null {
  const m = SPEC_ID.exec(id);
  return m ? { org: m[1] ?? null, jobId: m[2]! } : null;
}

/** Media of the space as an address the render service reads: an asset presigned for 2 hours, a live connector's
 * https address as it is, nothing for a sandbox stand-in or a job still running. */
export function mediaResolver(db: Db, spaceId: string, b: Bucket): MediaUrl {
  return async (m) => {
    if (m.kind === "url") return m.url;
    if (m.kind === "sandbox" || m.kind === "job" || m.kind === "failed") return null;
    const [a] = await db
      .select({ key: assets.objectKey })
      .from(assets)
      .where(and(eq(assets.id, m.assetId), eq(assets.spaceId, spaceId), eq(assets.status, "ready")));
    return a ? presignDownload(b, a.key, 2 * 3600) : null;
  };
}

export interface Cut {
  id: string;
  spaceId: string;
  campaignTitle: string;
  timeline: unknown;
  revision: number;
}

/** Start an export: the asset row (uploading) and the job's row first, then the spec to the service. A refusal of the
 * service ends both rows at once, so no asset waits for a job that never started. */
export async function enqueueRender(db: Db, input: { cut: Cut; aspect: Aspect; memberId: string; client: RenderClient; bucket?: Bucket }) {
  const b = input.bucket ?? (await renderBucket());
  const timeline = readTimeline(input.cut.timeline);
  if (!timeline.shots.length) throw new RenderUnavailable(422, "the cut has no shot to export");
  await checkCutRights(db, input.cut.spaceId, timeline);
  const logo = await lockedLogoOf(db, input.cut.spaceId);
  const assetId = crypto.randomUUID();
  const name = `${slugName(input.cut.campaignTitle)}-${input.aspect.replace(":", "x")}-r${input.cut.revision}.mp4`;
  const key = objectKey(input.cut.spaceId, assetId, name);
  await db.insert(assets).values({ id: assetId, spaceId: input.cut.spaceId, objectKey: key, name, contentType: "video/mp4", createdBy: input.memberId });
  const [job] = await db
    .insert(renderJobs)
    .values({ cutId: input.cut.id, spaceId: input.cut.spaceId, aspect: input.aspect, revision: input.cut.revision, assetId, createdBy: input.memberId })
    .returning();
  const outputUrl = await getSignedUrl(b.s3, new PutObjectCommand({ Bucket: b.bucket, Key: key, ContentType: "video/mp4" }), { expiresIn: 3 * 3600 });
  try {
    const spec = await buildSpec({
      id: await renderSpecId(job!.id),
      timeline,
      aspect: input.aspect,
      outputUrl,
      mediaUrl: mediaResolver(db, input.cut.spaceId, b),
      endCard: logo ? { logoUrl: await presignDownload(b, logo.objectKey, 2 * 3600) } : null,
    });
    const view = await input.client.submit(spec);
    const next = nextJobState({ status: "queued", progress: 0 }, view);
    if (next) await db.update(renderJobs).set({ ...next, startedAt: new Date() }).where(eq(renderJobs.id, job!.id));
  } catch (e) {
    await failJob(db, job!.id, e instanceof Error ? e.message : "the render service refused the job");
    throw e;
  }
  return job!.id;
}

async function failJob(db: Db, jobId: string, error: string) {
  await db.transaction(async (tx) => {
    const [row] = await tx.select().from(renderJobs).where(eq(renderJobs.id, jobId)).for("update");
    if (!row || row.status === "done" || row.status === "failed") return;
    await tx.update(renderJobs).set({ status: "failed", error: error.slice(0, 500), finishedAt: new Date() }).where(eq(renderJobs.id, jobId));
    await tx.update(assets).set({ status: "aborted" }).where(and(eq(assets.id, row.assetId), eq(assets.status, "uploading")));
  });
}

/** A report from the service, applied under the job's row lock. "done" is believed only when the object is in the
 * bucket: its size is read, and the asset becomes ready with it. The app reads it on its own address of the bucket:
 * the render network's one (S3_INTERNAL_ENDPOINT) is for the addresses the service is given and may not resolve here. */
export async function applyReport(db: Db, view: JobView, given?: Bucket): Promise<{ changed: boolean }> {
  const named = parseSpecId(view.id);
  // A report of another organization's job is never applied here, whatever its id says.
  if (!named || (named.org && named.org !== (await currentOrgSlug()))) return { changed: false };
  const report = { ...view, id: named.jobId };
  let size: number | null = null;
  if (report.status === "done") {
    const [a] = await db
      .select({ key: assets.objectKey })
      .from(renderJobs)
      .innerJoin(assets, eq(assets.id, renderJobs.assetId))
      .where(eq(renderJobs.id, report.id));
    if (!a) return { changed: false };
    try {
      const b = given ?? (await appBucket());
      const head = await b.s3.send(new HeadObjectCommand({ Bucket: b.bucket, Key: a.key }));
      size = head.ContentLength ?? null;
    } catch {
      size = null;
    }
    if (size === null) {
      await failJob(db, report.id, "the render service finished but the MP4 is not in the bucket");
      return { changed: true };
    }
  }
  if (report.status === "failed") {
    await failJob(db, report.id, report.error ?? "the render failed");
    return { changed: true };
  }
  return db.transaction(async (tx) => {
    const [row] = await tx.select().from(renderJobs).where(eq(renderJobs.id, report.id)).for("update");
    if (!row) return { changed: false };
    const next = nextJobState(row, report);
    if (!next) return { changed: false };
    await tx
      .update(renderJobs)
      .set({ ...next, ...(next.status === "done" ? { finishedAt: new Date() } : {}), ...(row.startedAt ? {} : { startedAt: new Date() }) })
      .where(eq(renderJobs.id, row.id));
    if (next.status === "done") await tx.update(assets).set({ status: "ready", size }).where(eq(assets.id, row.assetId));
    return { changed: true };
  });
}

/** The jobs of a cut, newest first; the ones still open are asked of the service when the callback may have been
 * missed (a job the service no longer knows has failed: it restarted). */
export async function rendersOf(db: Db, cutId: string, client: RenderClient | null, limit = 10) {
  const rows = await db.select().from(renderJobs).where(eq(renderJobs.cutId, cutId)).orderBy(desc(renderJobs.createdAt)).limit(limit);
  const open = rows.filter((r) => r.status === "queued" || r.status === "running");
  if (open.length && client) {
    for (const r of open) {
      try {
        const view = await client.status(await renderSpecId(r.id));
        if (view) await applyReport(db, view);
        else await failJob(db, r.id, "the render service lost the job (it restarted): export again");
      } catch {
        // the service is down for now: the rows stay as they are
      }
    }
    return db.select().from(renderJobs).where(inArray(renderJobs.id, rows.map((r) => r.id))).orderBy(desc(renderJobs.createdAt));
  }
  return rows;
}

export function configuredClient(): RenderClient | null {
  const r = config().render;
  return r ? renderClient(r) : null;
}

function slugName(title: string): string {
  return (
    title
      .normalize("NFKD")
      .replace(/[̀-ͯ]/g, "")
      .replace(/đ/g, "d")
      .replace(/Đ/g, "D")
      .replace(/[^A-Za-z0-9]+/g, "-")
      .replace(/^-|-$/g, "")
      .toLowerCase()
      .slice(0, 60) || "cut"
  );
}
