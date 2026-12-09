import { randomUUID } from "node:crypto";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import * as schema from "@/db/schema";
import { makeS3, type Bucket } from "@/lib/dam/s3";
import { PASS_MARK } from "@/lib/create/flow";
import { SpecError, ffmpegArgs, validateSpec, type RenderSpec } from "@/lib/render/engine";
import { END_CARD_COLOR, END_CARD_MS, applyReport, buildSpec, enqueueRender, type RenderClient } from "@/lib/render/jobs";
import { DEFAULT_GATES, GATES, runGates, type GateInput } from "@/lib/review/gates";
import { checkBrain } from "@/lib/brain/check";
import { VIDEO_FORMAT, cutAssets, findPlaceholders, refuseUnusable, subtitleBody } from "@/lib/video/review";
import { TimelineError, addShot, emptyTimeline, setMusic, type ShotVersion, type Timeline } from "@/lib/video/timeline";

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
vi.mock("@/lib/hub-as", () => ({
  hubAs: () => async () => new Response(null, { status: 503 }),
}));

const version = (media: ShotVersion["media"], durationMs = 2000): ShotVersion => ({
  n: 1,
  op: "generate",
  agent: "visual",
  connector: "kling",
  mode: "sandbox",
  prompt: "p",
  media,
  durationMs,
  findings: [],
  at: "t",
});

const spec = (over: Partial<RenderSpec> = {}): RenderSpec => ({
  id: "job-1",
  width: 1080,
  height: 1920,
  shots: [
    { durationMs: 1500, source: { color: "#1E2A44" }, caption: "Summer is here" },
    { durationMs: 2000, source: { url: "https://bucket.test/media/clip.mp4?sig=1" }, caption: "" },
  ],
  voice: [],
  music: null,
  output: { url: "https://bucket.test/media/out.mp4?X-Amz-Signature=secret" },
  ...over,
});
const endCard = { logoUrl: "https://bucket.test/media/logo.png?sig=9", durationMs: 2500, color: "#FFFFFF" };

describe("the end card", () => {
  it("is part of a valid spec, refused when its colour, host or length is wrong", () => {
    const s = spec({ endCard });
    expect(validateSpec(JSON.parse(JSON.stringify(s)))).toEqual(s);
    expect(validateSpec(spec({ endCard: null })).endCard).toBeUndefined();
    expect(() => validateSpec({ ...s, endCard: { ...endCard, color: "white" } })).toThrow(SpecError);
    expect(() => validateSpec({ ...s, endCard: { ...endCard, durationMs: 200 } })).toThrow(SpecError);
    expect(() => validateSpec({ ...s, endCard: { ...endCard, durationMs: 9000 } })).toThrow(SpecError);
    expect(() => validateSpec({ ...s, endCard: { ...endCard, logoUrl: "file:///etc/logo.png" } })).toThrow(SpecError);
    expect(() => validateSpec(s, (host) => host === "minio:9000")).toThrow(SpecError);
  });

  it("overlays the locked logo whole on a plain card after the last shot, with ffmpeg alone", () => {
    const plan = ffmpegArgs(spec({ endCard }), "/work/job-1", "/fonts/DejaVuSans.ttf");
    const graph = plan.args[plan.args.indexOf("-filter_complex") + 1]!;
    expect(plan.durationMs).toBe(6000);
    expect(plan.args).toContain("color=c=0xFFFFFF:s=1080x1920:r=30");
    const logo = plan.args.indexOf(endCard.logoUrl);
    expect(plan.args.slice(logo - 7, logo)).toEqual(expect.arrayContaining(["-loop", "1", "-t", "2.5", "-i"]));
    expect(graph).toContain("scale=432:432:force_original_aspect_ratio=decrease");
    expect(graph).toContain("overlay=x=(W-w)/2:y=(H-h)/2");
    expect(graph).toContain("concat=n=3:v=1:a=0");
    expect(graph).toMatch(/\[vend\]concat=n=3/);
    expect(plan.args.join(" ")).not.toMatch(/model|openai|kling|replicate/i);
    expect(ffmpegArgs(spec(), "/work/job-1", "/fonts/DejaVuSans.ttf").args).not.toContain(endCard.logoUrl);
  });

  it("is written into the spec only when the space locked a logo", async () => {
    const t = addShot(emptyTimeline(), { id: "a", title: "A", caption: "Hi", brief: "", version: version({ kind: "sandbox", ref: "x" }) });
    const base = { id: "j", timeline: t, aspect: "9:16" as const, outputUrl: "https://bucket.test/o", mediaUrl: async () => null };
    const withLogo = await buildSpec({ ...base, endCard: { logoUrl: endCard.logoUrl } });
    expect(withLogo.endCard).toEqual({ logoUrl: endCard.logoUrl, durationMs: END_CARD_MS, color: END_CARD_COLOR });
    expect(() => validateSpec(withLogo)).not.toThrow();
    expect((await buildSpec(base)).endCard).toBeUndefined();
  });
});

describe("the cut's subtitles in review", () => {
  it("finds the placeholders left in a text, each once and in order", () => {
    expect(findPlaceholders("Rates from [RATE_24M] for {{name}}, TBD, then [RATE_24M] and <<price>>; lorem ipsum")).toEqual([
      "[RATE_24M]",
      "{{name}}",
      "TBD",
      "<<price>>",
      "lorem ipsum",
    ]);
    expect(findPlaceholders("Save 5% [sic] today")).toEqual([]);
  });

  it("keeps the captions and the voice-over with their times as the version's body", () => {
    let t = addShot(emptyTimeline(), { id: "a", title: "Open", caption: "Summer is here", brief: "", version: version({ kind: "sandbox", ref: "a" }, 1500) });
    t = addShot(t, { id: "b", title: "Offer", caption: " ", brief: "", version: version({ kind: "sandbox", ref: "b" }) });
    t = {
      ...t,
      voice: [{ id: "v", shotId: "b", text: "Apply now", offsetMs: 500, durationMs: 1000, connector: "tts", voice: "f", mode: "sandbox", prompt: "", media: { kind: "sandbox", ref: "v" }, at: "t" }],
    };
    expect(subtitleBody(t)).toBe("00:00.0-00:01.5 Summer is here\nVO 00:02.0 Apply now");
  });

  it("fails the banned gate on a placeholder in the subtitles", () => {
    const clean = "Open an account today";
    const ready: GateInput = {
      filledSteps: ["context", "research", "empathy"],
      angleTotal: PASS_MARK,
      brain: checkBrain(clean, { banned: [], standards: [] }),
      dlp: { mode: "block", blocked: false, text: clean, findings: [] },
      formatsNeeded: [],
      formatsDelivered: [VIDEO_FORMAT],
      openPins: 0,
    };
    expect(runGates(ready).every((g) => g.passed)).toBe(true);
    const banned = runGates({ ...ready, placeholders: ["[RATE_24M]"] }).find((g) => g.key === "banned")!;
    expect(banned.passed).toBe(false);
    expect(banned.detail).toContain("placeholder [RATE_24M] in the subtitles");
  });
});

describe("the cut's usage rights", () => {
  it("names each shot and the music that may not go out", () => {
    let t = addShot(emptyTimeline(), { id: "a", title: "Hero", caption: "", brief: "", version: version({ kind: "asset", assetId: "11111111-1111-4111-8111-111111111111" }) });
    t = addShot(t, { id: "b", title: "B", caption: "", brief: "", version: version({ kind: "sandbox", ref: "b" }) });
    t = setMusic(t, { media: { kind: "asset", assetId: "22222222-2222-4222-8222-222222222222" }, name: "bed" });
    expect(cutAssets(t)).toEqual([
      { assetId: "11111111-1111-4111-8111-111111111111", where: "shot 1 (Hero)" },
      { assetId: "22222222-2222-4222-8222-222222222222", where: "music" },
    ]);
    expect(() => refuseUnusable(t, [])).not.toThrow();
    expect(() => refuseUnusable(t, [{ id: "22222222-2222-4222-8222-222222222222", reason: "bed.mp3: the licence expired on 2026-01-01" }])).toThrow(
      /music: bed\.mp3: the licence expired/,
    );
  });
});

const scratch = `cw_test_${randomUUID().replace(/-/g, "").slice(0, 12)}`;

describe.skipIf(!admin)("the video cut through review on PostgreSQL", () => {
  let adminPool: Pool;
  const db = () => drizzle(h.pool, { schema });
  const ids: Record<string, string> = {};
  const bucket: Bucket = { s3: makeS3({ endpoint: "http://bucket.test", region: "us-east-1", accessKeyId: "k", secretAccessKey: "s" }), bucket: "media" };
  bucket.s3.send = (async () => ({ ContentLength: 4321 })) as never;
  const specs: RenderSpec[] = [];
  const client: RenderClient = {
    submit: async (s) => {
      specs.push(s);
      return { id: s.id, status: "running", progress: 0, error: null, bytes: null };
    },
    status: async () => null,
  };
  const session = { login: "lead", token: "t" };

  async function asset(name: string, contentType: string, rights: { licence?: string; expires?: Date; channels?: string[] } = {}) {
    const [a] = await db()
      .insert(schema.assets)
      .values({
        spaceId: ids.space!,
        objectKey: `${ids.space}/${randomUUID()}/${name}`,
        name,
        contentType,
        status: "ready",
        createdBy: ids.member!,
        licence: rights.licence ?? null,
        rightsExpiresAt: rights.expires ?? null,
        channels: rights.channels ?? [],
      })
      .returning();
    return a!;
  }

  async function cutOf(t: Timeline, revision = 1) {
    await db().delete(schema.videoCuts).where(eq(schema.videoCuts.campaignId, ids.campaign!));
    const [cut] = await db().insert(schema.videoCuts).values({ campaignId: ids.campaign!, spaceId: ids.space!, timeline: t as never, createdBy: ids.member!, revision }).returning();
    return cut!;
  }

  async function exportCut(cut: { id: string; spaceId: string; timeline: unknown; revision: number }) {
    const id = await enqueueRender(db(), { cut: { ...cut, campaignTitle: "Summer 2026" }, aspect: "9:16", memberId: ids.member!, client, bucket });
    await applyReport(db(), { id, status: "done", progress: 100, error: null, bytes: 4321 }, bucket);
    return id;
  }

  const campaign = async () => {
    const { loadCampaign } = await import("@/lib/create/store");
    return (await loadCampaign(db(), ids.campaign!))!;
  };

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    h.pool = new Pool({ connectionString: url.toString(), max: 4 });
    await migrate(drizzle(h.pool), { migrationsFolder: "drizzle" });
    const [m] = await db().insert(schema.members).values({ hubLogin: "lead", displayName: "Lead" }).returning({ id: schema.members.id });
    const [s] = await db().insert(schema.spaces).values({ slug: "lumen-studio", name: "Lumen Studio" }).returning({ id: schema.spaces.id });
    const [c] = await db().insert(schema.campaigns).values({ spaceId: s!.id, title: "Summer 2026", sop: "key-visual", createdBy: m!.id }).returning({ id: schema.campaigns.id });
    await db()
      .insert(schema.creativeSteps)
      .values([
        { campaignId: c!.id, step: "context", payload: { notes: "brief" } },
        { campaignId: c!.id, step: "research", payload: { notes: "market" } },
        { campaignId: c!.id, step: "empathy", payload: { notes: "audience" } },
        { campaignId: c!.id, step: "angle", payload: { notes: "angle" }, score: 30 },
      ]);
    await db().insert(schema.bannedTerms).values({ spaceId: s!.id, term: "best bank", reason: "unsubstantiated superlative" });
    Object.assign(ids, { member: m!.id, space: s!.id, campaign: c!.id });
    const logo = await asset("logo-master.png", "image/png");
    await db().insert(schema.brandRules).values({
      spaceId: s!.id,
      kind: "lock",
      subtype: "logo",
      title: "The logo",
      text: "Use the master logo as supplied",
      status: "active",
      assetIds: [logo.id],
      createdBy: m!.id,
    });
    ids.logoKey = logo.objectKey;
  }, 60_000);

  afterAll(async () => {
    await h.pool?.end();
    await adminPool?.query(`DROP DATABASE IF EXISTS ${scratch}`);
    await adminPool?.end();
  });

  it("closes the export on an end card with the presigned master of the locked logo", async () => {
    const t = addShot(emptyTimeline(), { id: "a", title: "A", caption: "Summer is here", brief: "", version: version({ kind: "sandbox", ref: "a" }) });
    await exportCut(await cutOf(t));
    const s = specs.at(-1)!;
    expect(s.endCard).toMatchObject({ durationMs: END_CARD_MS, color: END_CARD_COLOR });
    expect(s.endCard!.logoUrl).toContain(`/media/${ids.logoKey}?`);
    expect(s.endCard!.logoUrl).toContain("X-Amz-Signature=");
    expect(s.output.url).toMatch(/X-Amz-Signature=/);
  });

  it("places a library clip with its rights, and refuses a shot or music whose rights expired", async () => {
    const { libraryPlacement } = await import("@/lib/video/review");
    const now = new Date("2026-12-01T00:00:00Z");
    const clip = await asset("beach.mp4", "video/mp4", { licence: "Stock licence 42", expires: new Date("2027-06-30T00:00:00Z"), channels: ["video", "social"] });
    const placed = await libraryPlacement(db(), ids.space!, clip.id, "clip", now);
    expect(placed).toEqual({ name: "beach.mp4", rights: { licence: "Stock licence 42", expiresAt: "2027-06-30T00:00:00.000Z", channels: ["video", "social"], regions: [] } });

    const old = await asset("old-shot.mp4", "video/mp4", { licence: "Stock licence 7", expires: new Date("2026-01-01T00:00:00Z") });
    const bed = await asset("old-bed.mp3", "audio/mpeg", { licence: "Music licence 3", expires: new Date("2026-02-01T00:00:00Z") });
    await expect(libraryPlacement(db(), ids.space!, old.id, "clip", now)).rejects.toMatchObject({ status: 422 });
    await expect(libraryPlacement(db(), ids.space!, bed.id, "music", now)).rejects.toMatchObject({ status: 422 });
    await expect(libraryPlacement(db(), ids.space!, bed.id, "clip", now)).rejects.toMatchObject({ status: 404 });
    const printOnly = await asset("print.jpg", "image/jpeg", { licence: "Print licence", channels: ["print"] });
    await expect(libraryPlacement(db(), ids.space!, printOnly.id, "clip", now)).rejects.toBeInstanceOf(TimelineError);

    const expiredShot = addShot(emptyTimeline(), { id: "a", title: "Beach", caption: "", brief: "", version: version({ kind: "asset", assetId: old.id }) });
    const before = specs.length;
    await expect(exportCut(await cutOf(expiredShot))).rejects.toMatchObject({ status: 422, message: expect.stringMatching(/shot 1 \(Beach\)/) });
    const expiredBed = setMusic(addShot(emptyTimeline(), { id: "a", title: "A", caption: "", brief: "", version: version({ kind: "asset", assetId: clip.id }) }), {
      media: { kind: "asset", assetId: bed.id },
      name: "old bed",
    });
    await expect(exportCut(await cutOf(expiredBed))).rejects.toMatchObject({ status: 422, message: expect.stringMatching(/music/) });
    expect(specs.length).toBe(before);
  });

  it("sends the finished export to review as a video version, through the gates and the three-level sign-off", async () => {
    const { submitCut } = await import("@/lib/video/submit");
    const { reviewOf } = await import("@/lib/review/store");
    const t = addShot(emptyTimeline(), { id: "a", title: "Open", caption: "Rates from [RATE_24M] a month", brief: "", version: version({ kind: "sandbox", ref: "a" }) });
    const cut = await cutOf(t, 4);
    const renderId = await exportCut(cut);
    const [job] = await db().select().from(schema.renderJobs).where(eq(schema.renderJobs.id, renderId));

    const made = await submitCut(db(), await campaign(), session, renderId);
    expect(made).toMatchObject({ ok: true, row: { version: 1 } });
    const [v] = await db().select().from(schema.deliverableVersions).where(eq(schema.deliverableVersions.campaignId, ids.campaign!));
    expect(v).toMatchObject({ format: "video", assetId: job!.assetId, body: "00:00.0-00:02.0 Rates from [RATE_24M] a month", note: "MP4 9:16, cut revision 4" });
    expect(await submitCut(db(), await campaign(), session, renderId)).toMatchObject({ ok: false, status: 409, error: "this export is version 1 already" });

    const [pin] = await db().insert(schema.videoPins).values({ cutId: cut.id, timeMs: 1200, body: "logo too small", createdBy: ids.member! }).returning();
    let review = await reviewOf(db(), await campaign(), null);
    const gate = (key: string) => review.gates.find((g) => g.key === key)!;
    expect(review.heads).toEqual([{ id: v!.id, format: "video", version: 1 }]);
    expect(review.gates.map((g) => g.key)).toEqual(DEFAULT_GATES);
    expect(GATES.every((g) => review.gates.some((r) => r.key === g.key))).toBe(true);
    expect(gate("proofing").passed).toBe(false);
    expect(gate("banned")).toMatchObject({ passed: false, detail: expect.stringContaining("[RATE_24M]") });
    expect(review.signoff).toMatchObject({ status: "open", next: "team_lead" });
    expect(review.signoff.chain.map((l) => l.key)).toEqual(["team_lead", "creative_director", "cmo"]);
    expect(review.headIds).toEqual([v!.id]);

    const { openPinsOf } = await import("@/lib/review/store");
    expect(await openPinsOf(db(), review.heads, ids.campaign!)).toEqual([{ format: "video", version: 1, body: "at 00:01.2: logo too small" }]);

    await db().update(schema.videoPins).set({ resolved: true }).where(eq(schema.videoPins.id, pin!.id));
    review = await reviewOf(db(), await campaign(), null);
    expect(gate("proofing").passed).toBe(true);
  });

  it("checks the subtitles for banned terms, and refuses an export that is stale, unfinished or of expired assets", async () => {
    const { submitCut } = await import("@/lib/video/submit");
    const { reviewOf } = await import("@/lib/review/store");
    const t = addShot(emptyTimeline(), { id: "a", title: "Open", caption: "The best bank in town", brief: "", version: version({ kind: "sandbox", ref: "a" }) });
    const cut = await cutOf(t, 5);
    const renderId = await exportCut(cut);
    expect(await submitCut(db(), await campaign(), session, renderId)).toMatchObject({ ok: true, row: { version: 2 } });
    const review = await reviewOf(db(), await campaign(), null);
    const banned = review.gates.find((g) => g.key === "banned")!;
    expect(banned.passed).toBe(false);
    expect(banned.detail).toContain("best bank");
    expect(banned.detail).not.toContain("placeholder");

    const again = await exportCut(cut);
    await db().update(schema.videoCuts).set({ revision: 6 }).where(eq(schema.videoCuts.id, cut.id));
    expect(await submitCut(db(), await campaign(), session, again)).toMatchObject({ ok: false, status: 409, error: expect.stringMatching(/export it again/) });
    expect(await submitCut(db(), await campaign(), session, randomUUID())).toMatchObject({ ok: false, status: 404 });

    const running = await enqueueRender(db(), { cut: { ...cut, revision: 6, campaignTitle: "Summer 2026" }, aspect: "9:16", memberId: ids.member!, client, bucket });
    expect(await submitCut(db(), await campaign(), session, running)).toMatchObject({ ok: false, status: 409, error: "the export has not finished" });

    const lapsing = await asset("lapsing.mp4", "video/mp4", { licence: "Stock licence 9", expires: new Date(Date.now() + 3_600_000), channels: ["video"] });
    const withClip = await cutOf(addShot(emptyTimeline(), { id: "a", title: "Beach", caption: "", brief: "", version: version({ kind: "asset", assetId: lapsing.id }) }), 7);
    const done = await exportCut(withClip);
    await db().update(schema.assets).set({ rightsExpiresAt: new Date(Date.now() - 1000) }).where(eq(schema.assets.id, lapsing.id));
    expect(await submitCut(db(), await campaign(), session, done)).toMatchObject({ ok: false, status: 422, code: "rights_expired" });
  });
});
