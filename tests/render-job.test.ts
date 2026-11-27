import { randomUUID } from "node:crypto";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import * as schema from "@/db/schema";
import { makeS3, type Bucket } from "@/lib/dam/s3";
import { sign, verify } from "@/lib/hmac";
import { RenderQueue, SpecError, clampConcurrency, duckExpression, ffmpegArgs, parseProgress, speechOf, validateSpec, wrapCaption, type JobView, type RenderSpec } from "@/lib/render/engine";
import { RenderUnavailable, applyReport, buildSpec, enqueueRender, isStillUrl, nextJobState, renderClient, rendersOf, type RenderClient } from "@/lib/render/jobs";
import { addShot, emptyTimeline, type ShotVersion, type Timeline } from "@/lib/video/timeline";
import { callbackSender, renderHandler, scrub, serviceEnv, type ServiceEnv } from "../render/server";

// The MP4 export: the spec the app writes, the ffmpeg command the render service runs on it, the service's queue and
// routes, the signed callback, and the job's rows on PostgreSQL. ffmpeg, the bucket and the service are fakes here: no
// request leaves the test. The PostgreSQL part needs TEST_DATABASE_URL (a server the test may create a scratch
// database on) and is skipped without it.

const admin = process.env.TEST_DATABASE_URL;
const h = vi.hoisted(() => ({ pool: null as unknown as import("pg").Pool, token: "render-token-0123456789" }));
vi.mock("@/db/client", async () => {
  const { drizzle: d } = await import("drizzle-orm/node-postgres");
  const s = await import("@/db/schema");
  return { db: () => d(h.pool, { schema: s }) };
});
vi.mock("@/lib/config", () => ({
  config: () => ({
    render: { url: "http://render.test", token: h.token },
    s3: { endpoint: "http://bucket.test", region: "us-east-1", bucket: "media", accessKeyId: "k", secretAccessKey: "s" },
  }),
}));

const out = { url: "https://bucket.test/media/out.mp4?X-Amz-Signature=secret" };
const spec = (over: Partial<RenderSpec> = {}): RenderSpec => ({
  id: "job-1",
  width: 1080,
  height: 1920,
  shots: [
    { durationMs: 1500, source: { color: "#1E2A44" }, caption: "Mùa hè rực rỡ" },
    { durationMs: 2000, source: { url: "https://bucket.test/media/clip.mp4?sig=1" }, caption: "" },
  ],
  voice: [{ url: "https://bucket.test/media/vo.mp3?sig=2", startMs: 300, durationMs: 1000 }],
  music: { url: "https://bucket.test/media/bed.mp3?sig=3", gainDb: -6, duckDb: -8, rampMs: 250 },
  output: out,
  ...over,
});

describe("the render spec", () => {
  it("accepts a well-formed spec and refuses what it cannot cut", () => {
    expect(validateSpec(JSON.parse(JSON.stringify(spec())))).toEqual(spec());
    expect(() => validateSpec({ ...spec(), width: 1000 })).toThrow(SpecError);
    expect(() => validateSpec({ ...spec(), shots: [] })).toThrow(SpecError);
    expect(() => validateSpec({ ...spec(), id: "../etc" })).toThrow(SpecError);
    expect(() => validateSpec({ ...spec(), shots: [{ durationMs: 1000, source: { color: "red" }, caption: "" }] })).toThrow(SpecError);
    expect(() => validateSpec({ ...spec(), output: { url: "file:///etc/passwd" } })).toThrow(SpecError);
  });

  it("reads and writes media only on the hosts it is allowed", () => {
    const only = (host: string) => host === "minio:9000";
    expect(() => validateSpec(spec(), only)).toThrow(SpecError);
    const inside = JSON.parse(JSON.stringify(spec()).replaceAll("https://bucket.test", "http://minio:9000")) as RenderSpec;
    expect(validateSpec(inside, only).output.url).toContain("minio:9000");
  });

  it("builds the ffmpeg command: stand-ins, captions from files, voice at its place, music ducked under it", () => {
    const plan = ffmpegArgs(spec(), "/work/job-1", "/fonts/DejaVuSans.ttf");
    const graph = plan.args[plan.args.indexOf("-filter_complex") + 1]!;
    expect(plan.durationMs).toBe(3500);
    expect(plan.output).toBe("/work/job-1/out.mp4");
    expect(plan.args).toContain("color=c=0x1E2A44:s=1080x1920:r=30");
    expect(plan.args).toContain("https://bucket.test/media/clip.mp4?sig=1");
    expect(graph).toContain("concat=n=2:v=1:a=0");
    expect(graph).toContain("textfile='/work/job-1/caption-0-0.txt'");
    expect(graph).not.toContain("Mùa hè");
    expect(plan.files).toEqual([{ path: "/work/job-1/caption-0-0.txt", content: "Mùa hè rực rỡ" }]);
    expect(graph).toContain("adelay=300:all=1");
    expect(graph).toContain(duckExpression(speechOf(spec().voice), 250));
    expect(graph).toContain("amix=inputs=3:duration=first:normalize=0");
    expect(plan.args.at(-1)).toBe("/work/job-1/out.mp4");
    expect(plan.args).toEqual(expect.arrayContaining(["-c:v", "libx264", "-movflags", "+faststart", "-progress", "pipe:1"]));
  });

  it("draws a caption with % as written, with drawtext's expansion off", () => {
    const s = spec();
    s.shots[0]!.caption = "Sale 50% off";
    const plan = ffmpegArgs(s, "/work/job-1", "/fonts/DejaVuSans.ttf");
    const graph = plan.args[plan.args.indexOf("-filter_complex") + 1]!;
    expect(graph).toContain("textfile='/work/job-1/caption-0-0.txt':expansion=none:");
    expect(plan.files).toEqual([{ path: "/work/job-1/caption-0-0.txt", content: "Sale 50% off" }]);
  });

  it("draws each line of a wrapped caption on its own, so no line break reaches drawtext", () => {
    const s = spec();
    s.shots[0]!.caption = "Cập nhật ứng dụng và xem hướng dẫn thanh toán QR tại các điểm chấp nhận được hỗ trợ trong chuyến đi";
    const plan = ffmpegArgs(s, "/work/job-1", "/fonts/DejaVuSans.ttf");
    expect(plan.files.length).toBeGreaterThan(1);
    expect(plan.files.every((f) => !f.content.includes("\n"))).toBe(true);
    expect(plan.files.map((f) => f.content).join(" ")).toBe(s.shots[0]!.caption);
    const graph = plan.args[plan.args.indexOf("-filter_complex") + 1]!;
    expect(graph.match(/drawtext=/g)).toHaveLength(plan.files.length);
  });

  it("moves a still image: slow zoom, then pan, faded at both ends, over the shot's own length", () => {
    const s = spec({
      shots: [
        { durationMs: 3000, source: { url: "https://bucket.test/media/a.png?sig=1" }, caption: "", still: true },
        { durationMs: 3000, source: { url: "https://bucket.test/media/b.jpg?sig=1" }, caption: "", still: true },
        { durationMs: 2000, source: { url: "https://bucket.test/media/c.mp4?sig=1" }, caption: "" },
      ],
    });
    const plan = ffmpegArgs(s, "/work/job-1", "/fonts/DejaVuSans.ttf");
    const graph = plan.args[plan.args.indexOf("-filter_complex") + 1]!;
    expect(plan.args.filter((a) => a === "-loop")).toHaveLength(2);
    expect(graph).toContain("zoompan=z='1+0.12*on/90':x='iw/2-(iw/zoom/2)'");
    expect(graph).toContain("zoompan=z=1.12:x='(iw-iw/zoom)*on/90'");
    expect(graph).toContain("fade=t=in:st=0:d=0.3,fade=t=out:st=2.7:d=0.3");
    expect(graph.match(/zoompan=/g)).toHaveLength(2);
    expect(plan.durationMs).toBe(8000);
  });

  it("keeps the still flag only on a shot from an address, and finds stills by extension", () => {
    const raw = JSON.parse(JSON.stringify(spec({ shots: [{ durationMs: 1000, source: { color: "#112233" }, caption: "", still: true }, { durationMs: 1000, source: { url: "https://bucket.test/m/x.webp?sig=1" }, caption: "", still: true }] })));
    const v = validateSpec(raw);
    expect(v.shots[0]!.still).toBeUndefined();
    expect(v.shots[1]!.still).toBe(true);
    expect(() => validateSpec({ ...raw, shots: [{ ...raw.shots[1], still: "yes" }] })).toThrow(SpecError);
    expect(isStillUrl("https://b.test/m/a.PNG?X-Amz-Signature=1")).toBe(true);
    expect(isStillUrl("https://b.test/m/a.mp4?name=a.png")).toBe(false);
  });

  it("mixes the music under the narration with the ducking curve", () => {
    const graph = ffmpegArgs(spec(), "/work/job-1", "/fonts/DejaVuSans.ttf").args.join(" ");
    expect(graph).toContain("volume='pow(10,(-6+(-8)*(min(clip((t-0.05)/0.25,0,1),clip((1.55-t)/0.25,0,1))))/20)':eval=frame[mus]");
    expect(graph).toContain("amix=inputs=3:duration=first:normalize=0");
  });

  it("wraps long captions and reads ffmpeg's progress", () => {
    expect(wrapCaption("one two three four five six", 9).split("\n").every((l) => l.length <= 9)).toBe(true);
    expect(parseProgress("frame=10\nout_time_us=1750000\nprogress=continue\n", 3500)).toBe(50);
    expect(parseProgress("progress=end\n", 3500)).toBe(100);
    expect(parseProgress("frame=1\n", 3500)).toBeNull();
  });
});

describe("the render queue", () => {
  it("runs at most its concurrency at once, refuses when full, and dedupes a retried job", async () => {
    let live = 0;
    let peak = 0;
    const release: (() => void)[] = [];
    const seen: JobView[] = [];
    const q = new RenderQueue({
      concurrency: 2,
      maxQueued: 1,
      onChange: (j) => seen.push(j),
      run: async (_s, progress) => {
        live++;
        peak = Math.max(peak, live);
        progress(40);
        await new Promise<void>((r) => release.push(r));
        live--;
        return { bytes: 10 };
      },
    });
    expect(q.submit(spec({ id: "a" }))).toMatchObject({ accepted: true, duplicate: false });
    expect(q.submit(spec({ id: "b" }))).toMatchObject({ accepted: true });
    expect(q.submit(spec({ id: "c" }))).toMatchObject({ accepted: true });
    expect(q.submit(spec({ id: "d" }))).toEqual({ accepted: false, reason: "full" });
    expect(q.submit(spec({ id: "a" }))).toMatchObject({ accepted: true, duplicate: true });
    expect(q.stats()).toEqual({ running: 2, queued: 1, concurrency: 2 });
    while (release.length || q.stats().running) {
      release.shift()?.();
      await new Promise((r) => setTimeout(r, 0));
    }
    await q.idle();
    expect(peak).toBe(2);
    expect(q.status("c")).toMatchObject({ status: "done", progress: 100, bytes: 10 });
    expect(seen.filter((j) => j.id === "a").map((j) => j.status)).toEqual(["queued", "running", "running", "done"]);
  });

  it("keeps the concurrency to 1 or 2 and reports a failure", async () => {
    expect([clampConcurrency(0), clampConcurrency(1), clampConcurrency(8), clampConcurrency(Number.NaN)]).toEqual([1, 1, 2, 1]);
    const q = new RenderQueue({ concurrency: 1, maxQueued: 1, run: async () => Promise.reject(new Error("ffmpeg failed")) });
    q.submit(spec());
    await q.idle();
    expect(q.status("job-1")).toMatchObject({ status: "failed", error: "ffmpeg failed" });
  });
});

describe("the render service", () => {
  let server: Server;
  let base: string;
  const e: ServiceEnv = { ...serviceEnv({ RENDER_TOKEN: h.token }), mediaHosts: ["bucket.test"] };
  const q = new RenderQueue({ concurrency: 1, maxQueued: 1, run: () => new Promise(() => undefined) });

  beforeAll(async () => {
    server = createServer(renderHandler(e, q));
    await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
    base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  });
  afterAll(() => new Promise<void>((r) => server.close(() => r())));

  it("refuses to start without a long enough token", () => {
    expect(() => serviceEnv({})).toThrow(/RENDER_TOKEN/);
    expect(() => serviceEnv({ RENDER_TOKEN: "short" })).toThrow(/RENDER_TOKEN/);
    expect(serviceEnv({ RENDER_TOKEN: h.token, RENDER_MEDIA_HOSTS: "Minio:9000, " }).mediaHosts).toEqual(["minio:9000"]);
  });

  it("answers health without a token, and nothing else", async () => {
    expect(await (await fetch(`${base}/health`)).json()).toEqual({ ok: true, running: 0, queued: 0, concurrency: 1 });
    expect((await fetch(`${base}/jobs`, { method: "POST", body: "{}" })).status).toBe(401);
    expect((await fetch(`${base}/jobs/job-1`, { headers: { Authorization: "Bearer wrong" } })).status).toBe(401);
  });

  it("queues a job, answers its status, and refuses a bad spec, a foreign host and a full queue", async () => {
    const auth = { Authorization: `Bearer ${h.token}`, "Content-Type": "application/json" };
    const client = renderClient({ url: base, token: h.token });
    expect(await client.submit(spec({ id: "s-1" }))).toMatchObject({ id: "s-1", status: "running" });
    expect((await fetch(`${base}/jobs`, { method: "POST", headers: auth, body: JSON.stringify(spec({ id: "s-1" })) })).status).toBe(200);
    expect(await client.status("s-1")).toMatchObject({ status: "running" });
    expect(await client.status("nope")).toBeNull();
    await expect(client.submit({ ...spec({ id: "s-x" }), width: 7 })).rejects.toMatchObject({ status: 422 });
    await expect(client.submit(spec({ id: "s-y", output: { url: "https://elsewhere.test/x.mp4" } }))).rejects.toMatchObject({ status: 422 });
    expect(await client.submit(spec({ id: "s-2" }))).toMatchObject({ status: "queued" });
    await expect(client.submit(spec({ id: "s-3" }))).rejects.toMatchObject({ status: 429 });
    await expect(renderClient({ url: "http://127.0.0.1:1", token: h.token }).submit(spec())).rejects.toBeInstanceOf(RenderUnavailable);
  });

  it("signs its callback, retries a final report, and never logs a presigned signature", async () => {
    const calls: { body: string; ts: string; sig: string }[] = [];
    let fails = 2;
    const fetchImpl = (async (_url: string, init: RequestInit) => {
      const headers = init.headers as Record<string, string>;
      calls.push({ body: String(init.body), ts: headers["x-render-timestamp"]!, sig: headers["x-render-signature"]! });
      return new Response("", { status: fails-- > 0 ? 503 : 200 });
    }) as unknown as typeof fetch;
    const send = callbackSender({ ...e, callbackUrl: "http://app.test/api/render/callback" }, fetchImpl, async () => undefined);
    await send({ id: "j", status: "done", progress: 100, error: null, bytes: 9 });
    expect(calls).toHaveLength(3);
    for (const c of calls) expect(verify(h.token, c.ts, c.body, c.sig)).toBe(true);
    expect(verify("other-token-0123456789", calls[0]!.ts, calls[0]!.body, calls[0]!.sig)).toBe(false);
    expect(scrub("open https://bucket.test/k.mp4?X-Amz-Signature=abc failed")).toBe("open https://bucket.test/k.mp4?... failed");
  });
});

describe("the job's state", () => {
  it("only moves forward and changes nothing once finished", () => {
    expect(nextJobState({ status: "queued", progress: 0 }, { status: "running", progress: 12.7 })).toEqual({ status: "running", progress: 12 });
    expect(nextJobState({ status: "running", progress: 40 }, { status: "running", progress: 30 })).toBeNull();
    expect(nextJobState({ status: "running", progress: 40 }, { status: "queued", progress: 0 })).toBeNull();
    expect(nextJobState({ status: "running", progress: 40 }, { status: "running", progress: 100 })).toEqual({ status: "running", progress: 99 });
    expect(nextJobState({ status: "running", progress: 40 }, { status: "done", progress: 100 })).toEqual({ status: "done", progress: 100 });
    expect(nextJobState({ status: "done", progress: 100 }, { status: "failed", progress: 0 })).toBeNull();
  });

  it("writes the cut's spec: sandbox shots as colour stand-ins, unplayable audio left out", async () => {
    const v = (media: ShotVersion["media"]): ShotVersion => ({ n: 1, op: "generate", agent: "visual", connector: "kling", mode: "sandbox", prompt: "p", media, durationMs: 2000, findings: [], at: "t" });
    let t: Timeline = addShot(emptyTimeline(), { id: "a", title: "A", caption: "Hello", brief: "", version: v({ kind: "sandbox", ref: "kling/a" }) });
    t = addShot(t, { id: "b", title: "B", caption: "", brief: "", version: v({ kind: "url", url: "https://cdn.test/b.mp4" }) });
    const s = await buildSpec({ id: "j", timeline: t, aspect: "16:9", outputUrl: "https://bucket.test/o", mediaUrl: async (m) => (m.kind === "url" ? m.url : null) });
    expect(s.width).toBe(1920);
    expect(s.shots.map((x) => x.source)).toEqual([{ color: t.shots[0]!.tone }, { url: "https://cdn.test/b.mp4" }]);
    expect(s.shots[0]!.caption).toBe("Hello");
    expect(s.music).toBeNull();
    expect(s.voice).toEqual([]);
    expect(() => validateSpec(s)).not.toThrow();
  });
});

// ---- on PostgreSQL ------------------------------------------------------------------------------------------------

const scratch = `cw_test_${randomUUID().replace(/-/g, "").slice(0, 12)}`;

describe.skipIf(!admin)("export jobs on PostgreSQL", () => {
  let adminPool: Pool;
  const db = () => drizzle(h.pool, { schema });
  const ids: Record<string, string> = {};
  let size: number | null = 4321;
  const bucket: Bucket = { s3: makeS3({ endpoint: "http://bucket.test", region: "us-east-1", bucket: "media", accessKeyId: "k", secretAccessKey: "s" }), bucket: "media" };
  bucket.s3.send = (async () => {
    if (size === null) throw new Error("NotFound");
    return { ContentLength: size };
  }) as never;

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    h.pool = new Pool({ connectionString: url.toString(), max: 4 });
    await migrate(drizzle(h.pool), { migrationsFolder: "drizzle" });
    const [m] = await db().insert(schema.members).values({ hubLogin: "lead", displayName: "lead" }).returning({ id: schema.members.id });
    const [s] = await db().insert(schema.spaces).values({ slug: "lumen-studio", name: "Lumen Studio" }).returning({ id: schema.spaces.id });
    const [c] = await db().insert(schema.campaigns).values({ spaceId: s!.id, title: "Mùa hè 2026", sop: "key-visual", createdBy: m!.id }).returning({ id: schema.campaigns.id });
    const v: ShotVersion = { n: 1, op: "generate", agent: "visual", connector: "kling", mode: "sandbox", prompt: "p", media: { kind: "sandbox", ref: "x" }, durationMs: 2000, findings: [], at: "t" };
    const timeline = addShot(emptyTimeline(), { id: "a", title: "A", caption: "Hi", brief: "", version: v });
    const [cut] = await db()
      .insert(schema.videoCuts)
      .values({ campaignId: c!.id, spaceId: s!.id, timeline: timeline as never, createdBy: m!.id, revision: 3 })
      .returning();
    Object.assign(ids, { member: m!.id, space: s!.id, cut: cut!.id });
  }, 60_000);

  afterAll(async () => {
    await h.pool?.end();
    await adminPool?.query(`DROP DATABASE IF EXISTS ${scratch}`);
    await adminPool?.end();
  });

  async function enqueue(client: RenderClient) {
    const [cut] = await db().select().from(schema.videoCuts).where(eq(schema.videoCuts.id, ids.cut!));
    return enqueueRender(db(), { cut: { id: cut!.id, spaceId: cut!.spaceId, campaignTitle: "Mùa hè 2026", timeline: cut!.timeline, revision: cut!.revision }, aspect: "9:16", memberId: ids.member!, client, bucket });
  }
  const rowOf = async (id: string) => {
    const [j] = await db().select().from(schema.renderJobs).where(eq(schema.renderJobs.id, id));
    const [a] = await db().select().from(schema.assets).where(eq(schema.assets.id, j!.assetId));
    return { job: j!, asset: a! };
  };

  it("hands the service a presigned PUT and makes the MP4 a new asset once it is in the bucket", async () => {
    const specs: RenderSpec[] = [];
    const client: RenderClient = {
      submit: async (s) => {
        specs.push(s);
        return { id: s.id, status: "running", progress: 0, error: null, bytes: null };
      },
      status: async () => null,
    };
    const id = await enqueue(client);
    expect(specs[0]!.output.url).toMatch(/^http:\/\/bucket\.test\/media\/.+mua-he-2026-9x16-r3\.mp4\?.*X-Amz-Signature=/);
    expect(specs[0]!.shots[0]!.source).toHaveProperty("color");
    let r = await rowOf(id);
    expect(r.job.status).toBe("running");
    expect(r.asset).toMatchObject({ status: "uploading", contentType: "video/mp4" });

    expect(await applyReport(db(), { id, status: "running", progress: 50, error: null, bytes: null }, bucket)).toEqual({ changed: true });
    expect(await applyReport(db(), { id, status: "running", progress: 20, error: null, bytes: null }, bucket)).toEqual({ changed: false });
    expect(await applyReport(db(), { id, status: "done", progress: 100, error: null, bytes: 4321 }, bucket)).toEqual({ changed: true });
    r = await rowOf(id);
    expect(r.job).toMatchObject({ status: "done", progress: 100 });
    expect(r.asset).toMatchObject({ status: "ready", size: 4321 });
    // a late failure report changes nothing
    expect(await applyReport(db(), { id, status: "failed", progress: 0, error: "late", bytes: null }, bucket)).toEqual({ changed: true });
    expect((await rowOf(id)).job.status).toBe("done");
  });

  it("does not believe 'done' when the MP4 is not in the bucket", async () => {
    const client: RenderClient = { submit: async (s) => ({ id: s.id, status: "queued", progress: 0, error: null, bytes: null }), status: async () => null };
    const id = await enqueue(client);
    size = null;
    await applyReport(db(), { id, status: "done", progress: 100, error: null, bytes: 1 }, bucket);
    size = 4321;
    const r = await rowOf(id);
    expect(r.job.status).toBe("failed");
    expect(r.asset.status).toBe("aborted");
  });

  it("ends both rows when the service refuses the job, and fails a job the service lost", async () => {
    const refusing: RenderClient = { submit: async () => Promise.reject(new RenderUnavailable(429, "full")), status: async () => null };
    await expect(enqueue(refusing)).rejects.toMatchObject({ status: 429 });
    const [refused] = await db().select().from(schema.renderJobs).where(eq(schema.renderJobs.error, "full"));
    expect(refused!.status).toBe("failed");
    expect((await rowOf(refused!.id)).asset.status).toBe("aborted");

    const forgetting: RenderClient = { submit: async (s) => ({ id: s.id, status: "queued", progress: 0, error: null, bytes: null }), status: async () => null };
    const id = await enqueue(forgetting);
    const rows = await rendersOf(db(), ids.cut!, forgetting);
    expect(rows.find((x) => x.id === id)).toMatchObject({ status: "failed" });
  });

  it("takes a signed callback only", async () => {
    const { POST } = await import("@/app/api/render/callback/route");
    const client: RenderClient = { submit: async (s) => ({ id: s.id, status: "queued", progress: 0, error: null, bytes: null }), status: async () => null };
    const id = await enqueue(client);
    const body = JSON.stringify({ id, status: "running", progress: 30, error: null, bytes: null });
    const ts = String(Math.floor(Date.now() / 1000));
    const call = (sig: string) => POST(new Request("http://app.test/api/render/callback", { method: "POST", headers: { "x-render-timestamp": ts, "x-render-signature": sig }, body }));
    expect((await call(sign("wrong-token-0123456789", ts, body))).status).toBe(401);
    const ok = await call(sign(h.token, ts, body));
    expect(ok.status).toBe(200);
    expect(await ok.json()).toEqual({ ok: true, changed: true });
    expect((await rowOf(id)).job).toMatchObject({ status: "running", progress: 30 });
  });
});
