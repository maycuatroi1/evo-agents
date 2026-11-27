import { randomUUID } from "node:crypto";
import type { AGUIEvent } from "@ag-ui/core";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import * as schema from "@/db/schema";
import { loadCampaign } from "@/lib/create/store";
import { messagesFrom } from "@/lib/agui/messages";
import { eventsOf, type ThreadRecord, type ThreadStore } from "@/lib/agui/store";
import type { Adapter } from "@/lib/connectors/adapters";
import { blankGovernance } from "@/lib/connectors/governance";
import { applyStep } from "@/lib/connectors/jobs";
import { adapterConnector, defaultRoute } from "@/lib/connectors/registry";
import type { CallRecord, ConnectorStore, ServiceDeps } from "@/lib/connectors/service";
import { pgConnectorStore } from "@/lib/connectors/store";
import type { Campaign } from "@/lib/create/store";
import type { HubCall, Inspection } from "@/lib/dlp";
import { translator } from "@/lib/i18n";
import { VIDEO_SLOTS, connectorsOf, storyboardShots, videoOps, type VideoCall, type VideoDeps } from "@/lib/video/agent";
import { askCrew, videoCaller } from "@/lib/video/service";
import { changeCut, ensureCut, pinsOf } from "@/lib/video/store";
import { videoView } from "@/lib/video/view";
import { parseVideoCommand, timeOf } from "@/lib/video/commands";
import { postExchange, videoChat } from "@/lib/video/thread";
import {
  DEFAULT_DUCK_DB,
  MAX_SHOT_MS,
  TimelineError,
  addShot,
  captions,
  clampPlayhead,
  currentVersion,
  duckAmount,
  duckExpression,
  emptyTimeline,
  layout,
  moveShot,
  musicDbAt,
  musicEnvelope,
  pendingJobs,
  pickVersion,
  pinPercent,
  placedVoice,
  pushVersion,
  readTimeline,
  removeShot,
  shotIndexAt,
  speechSegments,
  stepShot,
  timecode,
  totalMs,
  type ShotVersion,
  type Timeline,
} from "@/lib/video/timeline";

// The Video screen's timeline, the crew's commands and operations, all in memory: the hub and the connectors are
// fakes, so no request leaves the test.

const version = (durationMs: number, n = 1): ShotVersion => ({
  n,
  op: "generate",
  agent: "visual",
  connector: "kling",
  mode: "sandbox",
  prompt: "p",
  media: { kind: "sandbox", ref: "kling/x" },
  durationMs,
  findings: [],
  at: "2026-11-27T00:00:00.000Z",
});

function cut(...lengths: number[]): Timeline {
  return lengths.reduce((t, ms, i) => addShot(t, { id: `s${i + 1}`, title: `Shot ${i + 1}`, caption: `Caption ${i + 1}`, brief: `brief ${i + 1}`, version: version(ms) }), emptyTimeline());
}

/** Evaluate the ffmpeg expression the render service writes, at `sec` seconds, with the functions it uses. */
function evalExpression(expr: string, sec: number): number {
  const js = expr.replace(/\bt\b/g, String(sec));
  const fn = new Function("min", "max", "clip", `return ${js};`) as (...a: unknown[]) => number;
  return fn(Math.min, Math.max, (x: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, x)));
}

describe("timeline layout", () => {
  it("lays the shots end to end and finds the shot under the playhead", () => {
    const t = cut(3000, 2000, 4000);
    expect(layout(t).map((s) => [s.startMs, s.endMs])).toEqual([
      [0, 3000],
      [3000, 5000],
      [5000, 9000],
    ]);
    expect(totalMs(t)).toBe(9000);
    expect(shotIndexAt(t, 0)).toBe(0);
    expect(shotIndexAt(t, 2999)).toBe(0);
    expect(shotIndexAt(t, 3000)).toBe(1);
    expect(shotIndexAt(t, 99_000)).toBe(2);
    expect(shotIndexAt(emptyTimeline(), 0)).toBe(-1);
  });

  it("seeks by shot, staying on the cut at either end", () => {
    const t = cut(3000, 2000, 4000);
    expect(stepShot(t, 3500, 1)).toBe(5000);
    expect(stepShot(t, 3500, -1)).toBe(0);
    expect(stepShot(t, 6000, 1)).toBe(5000);
    expect(stepShot(t, 100, -1)).toBe(0);
    expect(clampPlayhead(t, -5)).toBe(0);
    expect(clampPlayhead(t, 50_000)).toBe(8999);
  });

  it("places captions over their shot and pins by second", () => {
    const t = cut(3000, 2000);
    expect(captions(t)).toEqual([
      { shotId: "s1", startMs: 0, endMs: 3000, text: "Caption 1" },
      { shotId: "s2", startMs: 3000, endMs: 5000, text: "Caption 2" },
    ]);
    expect(pinPercent(t, 2500)).toBe(50);
    expect(pinPercent(t, 9000)).toBe(100);
    expect(timecode(7500)).toBe("00:07.5");
    expect(timecode(61_000)).toBe("01:01.0");
  });

  it("keeps every version and puts an earlier one back", () => {
    const t0 = cut(3000);
    const { timeline: t1, version: v } = pushVersion(t0, "s1", { ...version(4500), op: "extend" });
    expect(v.n).toBe(2);
    expect(t1.shots[0]!.durationMs).toBe(4500);
    const t2 = pickVersion(t1, "s1", 1);
    expect(t2.shots[0]!.current).toBe(1);
    expect(t2.shots[0]!.durationMs).toBe(3000);
    expect(t2.shots[0]!.versions).toHaveLength(2);
    expect(() => pickVersion(t2, "s1", 9)).toThrow(TimelineError);
  });

  it("moves and removes shots, taking the removed shot's voice-over with it", () => {
    let t = cut(1000, 1000, 1000);
    t = moveShot(t, "s3", 0);
    expect(t.shots.map((s) => s.id)).toEqual(["s3", "s1", "s2"]);
    t = { ...t, voice: [voiceLine("v1", "s1", 0, 500)] };
    t = removeShot(t, "s1");
    expect(t.voice).toEqual([]);
  });

  it("reads anything that does not parse as an empty cut", () => {
    expect(readTimeline({ shots: "nope" })).toEqual(emptyTimeline());
    expect(readTimeline(cut(1000))).toEqual(cut(1000));
  });
});

function voiceLine(id: string, shotId: string, offsetMs: number, durationMs: number) {
  return { id, shotId, text: "x", offsetMs, durationMs, connector: "elevenlabs", voice: "warm", mode: "sandbox" as const, prompt: "x", media: { kind: "sandbox" as const, ref: "v" }, at: "t" };
}

describe("music ducked under speech", () => {
  const t: Timeline = { ...cut(3000, 3000), voice: [voiceLine("a", "s1", 500, 1000), voiceLine("b", "s1", 1200, 600), voiceLine("c", "s2", 1000, 9000)] };

  it("merges overlapping lines and cuts a line at the end of its shot", () => {
    expect(placedVoice(t).map((v) => [v.startMs, v.endMs])).toEqual([
      [500, 1500],
      [1200, 1800],
      [4000, 6000],
    ]);
    expect(speechSegments(t)).toEqual([
      { startMs: 500, endMs: 1800 },
      { startMs: 4000, endMs: 6000 },
    ]);
  });

  it("lowers the music fully under speech and ramps around it", () => {
    const seg = speechSegments(t);
    const ramp = t.music.rampMs;
    expect(duckAmount(1000, seg, ramp)).toBe(1);
    expect(duckAmount(3000, seg, ramp)).toBe(0);
    expect(duckAmount(500 - ramp / 2, seg, ramp)).toBeCloseTo(0.5, 5);
    expect(musicDbAt(t, 1000)).toBe(t.music.gainDb + DEFAULT_DUCK_DB);
    expect(musicDbAt(t, 3000)).toBe(t.music.gainDb);
    const env = musicEnvelope(t, 61);
    expect(env).toHaveLength(61);
    expect(Math.min(...env.map((p) => p.db))).toBe(t.music.gainDb + t.music.duckDb);
  });

  it("writes the same curve for ffmpeg as the preview draws", () => {
    const seg = speechSegments(t);
    const expr = duckExpression(seg, t.music.rampMs);
    for (let ms = 0; ms <= 6000; ms += 50) expect(evalExpression(expr, ms / 1000)).toBeCloseTo(duckAmount(ms, seg, t.music.rampMs), 3);
    expect(duckExpression([], 250)).toBe("0");
  });
});

describe("commands to the crew", () => {
  const t = cut(3000, 3000, 3000);

  it("reads the time a message points at", () => {
    expect(timeOf("ở giây 7 chậm lại")).toBe(7000);
    expect(timeOf("at 4.5s make it warmer")).toBe(4500);
    expect(timeOf("00:07.5 thay cảnh")).toBe(7500);
    expect(timeOf("no time here")).toBeNull();
  });

  it("picks the work and the shot from the words, or the shot under the playhead", () => {
    expect(parseVideoCommand("dựng từ storyboard", t, 0)).toEqual({ op: "build" });
    expect(parseVideoCommand("kéo dài shot 2 thêm 1.5 giây", t, 0)).toMatchObject({ op: "extend", shotId: "s2", ms: 1500 });
    expect(parseVideoCommand("ở giây 7 làm lại chậm hơn", t, 0)).toMatchObject({ op: "replace", shotId: "s3" });
    expect(parseVideoCommand("replace with a sunset", t, 4000)).toMatchObject({ op: "replace", shotId: "s2" });
    expect(parseVideoCommand("lồng tiếng cho cả video", t, 0)).toMatchObject({ op: "voice" });
    expect(parseVideoCommand("logo hơi nhỏ", t, 5200)).toEqual({ op: "pin", atMs: 5200, body: "logo hơi nhỏ" });
  });

  it("reads a storyboard into shots", () => {
    expect(storyboardShots("1. Opening: city at dawn | Mùa hè rực rỡ\n- product close-up\n\n")).toEqual([
      { title: "Opening", brief: "city at dawn", caption: "Mùa hè rực rỡ" },
      { title: "product close-up", brief: "product close-up", caption: "" },
    ]);
  });
});

// ---- the crew's operations -------------------------------------------------------------------------------------------

function fakeHub(decide: (text: string) => Inspection) {
  const calls: string[] = [];
  const hub: HubCall = async (path, init) => {
    const { text } = JSON.parse(String(init?.body)) as { text: string };
    calls.push(`${path} ${text}`);
    return Response.json(decide(text));
  };
  return { hub, calls };
}

/** An approval as the Connectors screen records it. */
const ok = { by: "it.lead", at: "2026-11-01T00:00:00Z" };

/** The connector tables in memory, as `governedCall` reads them: every connector on for the space, no key and no
 * approval unless given; the voice route takes the space's own level (an admin raised it from public). */
function memConnectors(o: { keys?: string[]; approved?: string[]; off?: string[] } = {}) {
  const records: CallRecord[] = [];
  const jobs: { id: string; callId: string; handle: string }[] = [];
  const store: ConnectorStore = {
    governance: async (c) => ({ ...blankGovernance(c), ...(o.approved?.includes(c) ? { itApproval: ok, legalApproval: ok } : {}) }),
    hasKey: async (c) => !!o.keys?.includes(c),
    credentials: async (c) => (o.keys?.includes(c) ? { apiKey: `fake-${c}` } : null),
    spaceEnabled: async (c) => !o.off?.includes(c),
    route: async (slot) => ({ ...defaultRoute(slot), ...(slot === VIDEO_SLOTS.voice ? { maxLevel: "internal" as const } : {}) }),
    connectorSpent: async () => 0,
    slotSpent: async () => 0,
    record: async (call) => {
      records.push(call);
      return `call-${records.length}`;
    },
    enqueue: async (job) => {
      const id = randomUUID();
      jobs.push({ id, callId: job.callId, handle: job.handle });
      return { jobId: id, webhookUrl: null };
    },
    started: async (jobId, handle) => {
      const j = jobs.find((x) => x.id === jobId);
      if (j) j.handle = handle;
    },
    settle: async () => true,
  };
  return { store, records, jobs };
}

/** Service deps on a store, with fake adapters: no request leaves the test. */
function serviceOn(store: ConnectorStore, adapters: Record<string, Adapter> = {}, ingest: ServiceDeps["ingest"] = async () => []): ServiceDeps {
  return {
    store,
    hub: null,
    http: (async () => {
      throw new Error("no network in tests");
    }) as typeof fetch,
    adapters,
    ingest,
    emit: async () => undefined,
  };
}

/** Video's governed call on `deps`, recording what Video asked for. */
function spyCall(deps: ServiceDeps) {
  const asked: VideoCall[] = [];
  const call = videoCaller(deps, { campaign: { id: "c1", spaceId: "sp1", hubProject: "lumen-studio" } as Campaign, login: "lead", memberId: "m1" });
  return {
    asked,
    call: (v: VideoCall) => {
      asked.push(v);
      return call(v);
    },
  };
}

const clean = (text: string): Inspection => ({ mode: "redact", blocked: false, text, findings: [] });
let seq = 0;
const deps = (hub: HubCall, call: VideoDeps["call"]): VideoDeps => ({ hub, project: "lumen-studio", call, newId: () => `id-${++seq}`, now: () => new Date("2026-11-27T00:00:00Z") });
const routed = (slot: string) => defaultRoute(slot).primary!.connector;

describe("the crew's operations through governed connectors, after DLP", () => {
  it("generates a shot with the masked prompt, through the video route's connector", async () => {
    const { hub, calls } = fakeHub((text) => ({ mode: "redact", blocked: false, text: text.replace("CIF 123456", "[REDACTED:cif]"), findings: [{ kind: "cif", count: 1 }] }));
    const { store, records } = memConnectors();
    const spy = spyCall(serviceOn(store));
    const r = await videoOps(deps(hub, spy.call)).generate(emptyTimeline(), { brief: "Customer CIF 123456 at the counter", aspect: "9:16" });
    // Inspected once, by Video: the governed call takes the inspection and has no hub of its own here.
    expect(calls).toHaveLength(1);
    expect(calls[0]).toMatch(/^\/v1\/projects\/lumen-studio\/dlp\/inspect /);
    expect(spy.asked).toHaveLength(1);
    expect(spy.asked[0]!.prompt).not.toContain("123456");
    const via = routed(VIDEO_SLOTS.video);
    expect(connectorsOf("video").map((c) => c.id)).toContain(via);
    expect(records).toMatchObject([{ connector: via, slot: VIDEO_SLOTS.video, status: "sandbox", dlpFindings: [{ kind: "cif", count: 1 }] }]);
    expect(records[0]!.excerpt).not.toContain("123456");
    const shot = r.timeline.shots[0]!;
    expect(shot.versions[0]).toMatchObject({ op: "generate", agent: "visual", connector: via, mode: "sandbox", media: { kind: "sandbox" }, findings: [{ kind: "cif", count: 1 }] });
    expect(shot.versions[0]!.prompt).toContain("[REDACTED:cif]");
    expect(r.lines.map((l) => l.tool)).toEqual(["dlp.inspect", `${via}.generate`]);
  });

  it("sends nothing to the connector when the policy blocks the prompt", async () => {
    const { hub } = fakeHub((text) => ({ mode: "block", blocked: true, text, findings: [{ kind: "account_number", count: 1 }] }));
    const { store, records } = memConnectors();
    const spy = spyCall(serviceOn(store));
    const t = cut(3000);
    const r = await videoOps(deps(hub, spy.call)).replace(t, { shotId: "s1", instruction: "show account 0123456789012" });
    expect(spy.asked).toEqual([]);
    expect(records).toEqual([]);
    expect(r.timeline).toBe(t);
    expect(r.apply(t)).toBe(t);
    expect(r.blocked).toHaveLength(1);
    expect(r.lines[0]).toMatchObject({ tool: "dlp.inspect", result: "blocked", tone: "bad" });
  });

  it("extends and replaces a shot as new versions, applied to the cut as it is by then", async () => {
    const { hub } = fakeHub(clean);
    const { store, records } = memConnectors();
    const ops = videoOps(deps(hub, spyCall(serviceOn(store)).call));
    const t = cut(3000, 2000);
    const ext = await ops.extend(t, { shotId: "s1", ms: 1500 });
    expect(ext.timeline.shots[0]!.durationMs).toBe(4500);
    expect(ext.timeline.shots[0]!.versions.map((v) => v.op)).toEqual(["generate", "extend"]);
    // A remake stays on the shot's own connector, under the route's ceiling and cap.
    expect(records[0]).toMatchObject({ connector: "kling", slot: VIDEO_SLOTS.video });
    // someone edited the other shot's caption meanwhile: the extension lands without undoing it
    const fresh = { ...t, shots: t.shots.map((s) => (s.id === "s2" ? { ...s, caption: "edited" } : s)) };
    const saved = ext.apply(fresh);
    expect(saved.shots[1]!.caption).toBe("edited");
    expect(saved.shots[0]!.durationMs).toBe(4500);
    await expect(ops.extend(t, { shotId: "s1", ms: MAX_SHOT_MS })).rejects.toBeInstanceOf(TimelineError);
    const rep = await ops.replace(t, { shotId: "s2", instruction: "warmer light" });
    expect(rep.timeline.shots[1]!.current).toBe(2);
    expect(rep.timeline.shots[1]!.versions[1]).toMatchObject({ op: "replace", note: "warmer light" });
  });

  it("reads the captions through the voice route and ducks the music under them", async () => {
    const { hub } = fakeHub(clean);
    const { store, records } = memConnectors();
    const spy = spyCall(serviceOn(store));
    const r = await videoOps(deps(hub, spy.call)).voice(cut(3000, 3000), { shotIds: null, voice: "warm" });
    // The voice model reads its prompt aloud: the caption alone, the voice as a parameter.
    expect(spy.asked.map((a) => [a.prompt, a.request?.voice])).toEqual([
      ["Caption 1", "warm"],
      ["Caption 2", "warm"],
    ]);
    const via = routed(VIDEO_SLOTS.voice);
    expect(records.map((x) => [x.connector, x.slot])).toEqual([
      [via, VIDEO_SLOTS.voice],
      [via, VIDEO_SLOTS.voice],
    ]);
    expect(r.agent).toBe("producer");
    expect(r.timeline.voice).toHaveLength(2);
    expect(r.lines.map((l) => l.tool)).toEqual(["dlp.inspect", `${via}.tts`, "dlp.inspect", `${via}.tts`, "audio.duck"]);
    expect(speechSegments(r.timeline)).toHaveLength(2);
  });

  it("refuses a connector that does not make the capability", async () => {
    const { hub } = fakeHub(clean);
    const { store } = memConnectors();
    const voiceOnly = connectorsOf("voice")[0]!.id;
    await expect(videoOps(deps(hub, spyCall(serviceOn(store)).call)).generate(emptyTimeline(), { brief: "x", aspect: "1:1", connector: voiceOnly })).rejects.toMatchObject({ status: 400 });
  });

  it("says in the chat why the gate refused, and changes nothing on the cut", async () => {
    const { hub } = fakeHub(clean);
    // Both of the route's models have a key and neither is approved yet.
    const route = defaultRoute(VIDEO_SLOTS.video);
    const { store, records } = memConnectors({ keys: [route.primary!.connector, route.fallback!.connector] });
    const { store: thread, log } = memThread();
    const before = cut(3000);
    const out = await askCrew(
      {
        db: null as never,
        campaign: { id: "c1", spaceId: "sp1", hubProject: "lumen-studio" } as Campaign,
        cut: { id: "cut1", timeline: before, aspect: "9:16", revision: 4 } as never,
        memberId: "m1",
        person: "lead",
        hub,
        call: spyCall(serviceOn(store)).call,
        thread: thread as never,
        t: translator("en"),
      },
      { op: "generate", brief: "a lantern at dusk", text: "add a lantern shot" },
    );
    expect(out).toMatchObject({ refused: 1, pending: 0, shotId: null });
    expect(out.cut.revision).toBe(4);
    expect(records).toMatchObject([{ status: "refused", reason: "not_approved" }]);
    const chat = videoChat(messagesFrom(log));
    const reply = chat.find((m) => m.role === "agent")!;
    expect(reply.text).toMatch(/^The connector gate refused the call, nothing changed on the cut: .*not approved/);
    expect(reply.lines.map((l) => [l.tool, l.tone])).toEqual([
      ["dlp.inspect", "ok"],
      [`${route.primary!.connector}.generate`, "bad"],
    ]);
    expect(reply.lines[1]!.result).toMatch(/^refused: .*not approved/);
    // The same refusal in Vietnamese.
    const vi = translator("vi");
    expect(vi("video.tool.refused")).not.toBe("refused");
  });

  it("fills the shot with the asset a live connector answered at once", async () => {
    const { hub } = fakeHub(clean);
    const via = routed(VIDEO_SLOTS.video);
    const { store, records } = memConnectors({ keys: [via], approved: [via] });
    const assetId = randomUUID();
    const submitted: string[] = [];
    const adapter: Adapter = {
      id: "veo",
      submit: async (req) => {
        submitted.push(req.prompt);
        return { state: "done", outputs: [{ kind: "url", url: "https://cdn.provider.example/v.mp4", contentType: "video/mp4" }], usage: { units: 3, costUsd: 1.2 } };
      },
    };
    const model = adapterConnector(via)!.models.find((m) => m.id === defaultRoute(VIDEO_SLOTS.video).primary!.model)!;
    const r = await videoOps(deps(hub, spyCall(serviceOn(store, { [model.adapter]: adapter }, async () => [assetId])).call)).generate(emptyTimeline(), { brief: "a lantern", aspect: "9:16" });
    expect(submitted).toHaveLength(1);
    expect(r.pending).toBe(0);
    expect(r.timeline.shots[0]!.versions[0]).toMatchObject({ connector: via, mode: "live", media: { kind: "asset", assetId } });
    expect(r.lines[1]).toMatchObject({ tool: `${via}.generate`, result: "live", tone: "ok" });
    // A long connector's call is recorded pending with its job first, then settled in place with what it made.
    expect(records).toMatchObject([{ connector: via, status: "pending", mode: "live" }]);
  });
});

function memThread() {
  let rec: ThreadRecord = { id: "th", seq: 0, state: {}, internal: {} };
  const log: AGUIEvent[] = [];
  const store: ThreadStore = {
    async read() {
      return structuredClone(rec);
    },
    async write(fn) {
      const change = fn(structuredClone(rec));
      const events = eventsOf(rec.state, change.state, change.events);
      for (const e of events) log.push(e.event);
      rec = { ...rec, seq: rec.seq + events.length };
      return change.result;
    },
  };
  return { store, log };
}

describe("the exchange on the campaign's thread", () => {
  it("writes the person's message, the tool calls and the reply, and reads them back as the chat", async () => {
    let rec: ThreadRecord = { id: "th", seq: 0, state: {}, internal: {} };
    const log: AGUIEvent[] = [];
    const store: ThreadStore = {
      async read() {
        return structuredClone(rec);
      },
      async write(fn) {
        const change = fn(structuredClone(rec));
        const events = eventsOf(rec.state, change.state, change.events);
        for (const e of events) log.push(e.event);
        rec = { ...rec, seq: rec.seq + events.length };
        return change.result;
      },
    };
    const t = translator("en");
    await postExchange(store, { user: { name: "an.nguyen", text: "shot 2 longer" }, agent: "visual", reply: t("video.reply.extended", { n: 2, s: 1.5 }), lines: [{ agent: "compliance", tool: "dlp.inspect", summary: "shot 2 prompt", result: "clean", tone: "ok" }] });
    await postExchange(store, { user: null, agent: "producer", reply: "done", lines: [] });
    const chat = videoChat(messagesFrom(log));
    expect(chat.map((m) => [m.role, m.name])).toEqual([
      ["user", "an.nguyen"],
      ["agent", "visual"],
      ["agent", "producer"],
    ]);
    expect(chat[1]!.text).toBe("Extended shot 2 by 1.5 s.");
    expect(chat[1]!.lines).toEqual([{ agent: "compliance", tool: "dlp.inspect", summary: "shot 2 prompt", result: "clean", tone: "ok" }]);
  });
});

// ---- on PostgreSQL ------------------------------------------------------------------------------------------------

const admin = process.env.TEST_DATABASE_URL;
const scratch = `cw_test_${randomUUID().replace(/-/g, "").slice(0, 12)}`;

describe.skipIf(!admin)("the crew on a cut, on PostgreSQL", () => {
  let adminPool: Pool;
  let pool: Pool;
  const db = () => drizzle(pool, { schema });
  let campaignId = "";
  let member = "";
  /** One video connector the space keeps off: the screen shows it refused. */
  const off = connectorsOf("video").at(-1)!.id;

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    pool = new Pool({ connectionString: url.toString(), max: 4 });
    await migrate(drizzle(pool), { migrationsFolder: "drizzle" });
    const [m] = await db().insert(schema.members).values({ hubLogin: "lead", displayName: "lead" }).returning({ id: schema.members.id });
    const [sp] = await db().insert(schema.spaces).values({ slug: "lumen-studio", name: "Lumen Studio", hubProject: "lumen-hub" }).returning({ id: schema.spaces.id });
    const [c] = await db().insert(schema.campaigns).values({ spaceId: sp!.id, title: "Summer", sop: "key-visual", createdBy: m!.id }).returning({ id: schema.campaigns.id });
    await db()
      .insert(schema.deliverableVersions)
      .values({ campaignId: c!.id, format: "storyboard", version: 1, body: "Opening: city at dawn | Summer is here\nProduct: close-up of the card | Tap to pay\nEnd: logo lock-up", createdBy: m!.id });
    campaignId = c!.id;
    member = m!.id;
    // An admin turned the video and voice connectors on for the space and let the voice route take its level.
    const all = [...connectorsOf("video"), ...connectorsOf("voice")];
    await db().insert(schema.connectorSpaces).values(all.map((x) => ({ connector: x.id, spaceId: sp!.id, enabled: x.id !== off })));
    const voice = defaultRoute(VIDEO_SLOTS.voice);
    await db().insert(schema.connectorRoutes).values({ slot: VIDEO_SLOTS.voice, primary: voice.primary, fallback: voice.fallback, maxLevel: "internal", monthlyCapUsd: voice.monthlyCapUsd });
  }, 60_000);

  afterAll(async () => {
    await pool?.end();
    await adminPool?.query(`DROP DATABASE IF EXISTS ${scratch}`);
    await adminPool?.end();
  });

  it("builds the cut from the storyboard, voices it, pins a note, and the screen reads it all back", async () => {
    const campaign = (await loadCampaign(db(), campaignId))!;
    const { hub, calls } = fakeHub(clean);
    const { store, log } = memThread();
    const t = translator("en");
    const call = videoCaller(serviceOn(pgConnectorStore(db())), { campaign, login: "lead", memberId: member });
    const ctx = async () => ({ db: db(), campaign, cut: await ensureCut(db(), campaign, member), memberId: member, person: "lead", hub, call, thread: store as never, t });
    const made = () => db().select().from(schema.connectorCalls).where(eq(schema.connectorCalls.campaignId, campaignId));

    const built = await askCrew(await ctx(), { op: "build", text: "dựng từ storyboard" });
    expect(built.cut.revision).toBe(1);
    expect((await made()).map((r) => [r.connector, r.slot, r.status])).toEqual(Array(3).fill([routed(VIDEO_SLOTS.video), VIDEO_SLOTS.video, "sandbox"]));
    expect(calls.every((c) => c.startsWith("/v1/projects/lumen-hub/dlp/inspect "))).toBe(true);

    // an edit lands while the crew voices the cut: both are kept
    const voiced = askCrew(await ctx(), { op: "voice", shotIds: null });
    await changeCut(db(), built.cut.id, (x) => ({ aspect: "1:1", timeline: x }));
    const after = await voiced;
    expect(after.cut.aspect).toBe("1:1");
    await askCrew(await ctx(), { op: "pin", atMs: 2500, body: "logo too small", text: "logo too small" });

    const view = await videoView(db(), campaign, null);
    expect(view.cut.timeline.shots.map((s) => s.title)).toEqual(["Opening", "Product", "End"]);
    expect(view.cut.timeline.voice).toHaveLength(2);
    expect(view.pins.map((p) => [p.timeMs, p.body])).toEqual([[2500, "logo too small"]]);
    expect((await pinsOf(db(), built.cut.id)).length).toBe(1);
    // The registry's connectors, each as the gate takes it for the space now: no key is sandbox, off is refused.
    expect(view.connectors.map((c) => c.id)).toEqual([...connectorsOf("video"), ...connectorsOf("voice")].map((c) => c.id));
    for (const c of view.connectors) expect([c.id, c.mode]).toEqual([c.id, c.id === off ? "refused" : "sandbox"]);
    expect(view.connectors.find((c) => c.id === off)!.reason).toMatch(/not on for this brand space/);
    expect(view.renderReady).toBe(false);

    const chat = videoChat(messagesFrom(log));
    expect(chat.filter((m) => m.role === "agent").map((m) => m.text)).toEqual([
      "Built the cut: 3 shots from the storyboard.",
      "Voice-over ready: 2 lines, music ducked under them.",
      "Pinned at 00:02.5. The crew will pick it up on the next pass.",
    ]);
  });

  it("leaves a shot generating on a long job, then fills it in when the job settles", async () => {
    const campaign = (await loadCampaign(db(), campaignId))!;
    const { hub } = fakeHub(clean);
    const { store: thread, log } = memThread();
    const via = routed(VIDEO_SLOTS.video);
    const target = defaultRoute(VIDEO_SLOTS.video).primary!;
    const adapterId = adapterConnector(via)!.models.find((m) => m.id === target.model)!.adapter;
    // The routed connector has a key and both approvals; its provider takes the job and answers later.
    const pg = pgConnectorStore(db());
    const store: ConnectorStore = {
      ...pg,
      hasKey: async (c) => c === via || pg.hasKey(c),
      credentials: async (c) => (c === via ? { apiKey: "fake-key" } : pg.credentials(c)),
      governance: async (c) => (c === via ? { ...blankGovernance(c), itApproval: ok, legalApproval: ok } : pg.governance(c)),
    };
    const adapter: Adapter = { id: adapterId, submit: async () => ({ state: "pending", handle: "operations/op-1", progress: 0.1 }) };
    const ingest: ServiceDeps["ingest"] = async (outputs, into) =>
      (
        await db()
          .insert(schema.assets)
          .values(outputs.map((_, i) => ({ spaceId: into.spaceId, objectKey: `k/${randomUUID()}`, name: `${into.name}-${i}`, contentType: "video/mp4", size: 1, status: "ready" as const, createdBy: into.memberId })))
          .returning({ id: schema.assets.id })
      ).map((r) => r.id);
    const service = serviceOn(store, { [adapterId]: adapter }, ingest);
    const call = videoCaller(service, { campaign, login: "lead", memberId: member });
    const cutRow = await ensureCut(db(), campaign, member);

    const out = await askCrew({ db: db(), campaign, cut: cutRow, memberId: member, person: "lead", hub, call, thread: thread as never, t: translator("en") }, { op: "generate", brief: "a lantern at dusk" });
    expect(out).toMatchObject({ pending: 1, refused: 0 });
    let view = await videoView(db(), campaign, null, store);
    const shot = view.cut.timeline.shots.find((s) => s.id === out.shotId)!;
    const v = shot.versions[0]!;
    expect(v).toMatchObject({ connector: via, mode: "live", media: { kind: "job" } });
    const jobId = (v.media as { jobId: string }).jobId;
    expect(view.connectors.find((c) => c.id === via)!.mode).toBe("live");
    const reply = videoChat(messagesFrom(log)).find((m) => m.role === "agent")!;
    expect(reply.text).toMatch(/still generating/);
    expect(reply.lines.at(-1)).toMatchObject({ tool: `${via}.generate`, result: "live, generating", tone: "warn" });

    // Read again before the job ends: still generating, nothing saved.
    const revision = view.cut.revision;
    view = await videoView(db(), campaign, null, store);
    expect(view.cut.revision).toBe(revision);

    // The worker hears from the provider: the job ends with a clip, stored as an asset of the space.
    const [job] = await db().select().from(schema.connectorJobs).where(eq(schema.connectorJobs.id, jobId));
    expect(job).toMatchObject({ status: "running", handle: "operations/op-1", campaignId });
    await applyStep(service, db(), job!, { state: "done", outputs: [{ kind: "url", url: "https://cdn.provider.example/v.mp4", contentType: "video/mp4" }], usage: { units: 3, costUsd: 1.2 } });
    const [ended] = await db().select().from(schema.connectorCalls).where(eq(schema.connectorCalls.id, job!.callId));
    expect(ended!.status).toBe("ok");

    view = await videoView(db(), campaign, null, store);
    const filled = currentVersion(view.cut.timeline.shots.find((s) => s.id === out.shotId)!);
    expect(filled).toMatchObject({ connector: via, mode: "live", media: { kind: "asset", assetId: ended!.assetIds[0] } });
    expect(pendingJobs(view.cut.timeline)).toEqual([]);

    // Another shot whose job fails for good: the route's fallback (no key, so sandbox) takes over and the shot follows it.
    const again = await askCrew({ db: db(), campaign, cut: await ensureCut(db(), campaign, member), memberId: member, person: "lead", hub, call, thread: thread as never, t: translator("en") }, { op: "generate", brief: "a lantern at night" });
    const cut2 = (await videoView(db(), campaign, null, store)).cut.timeline;
    const lost = currentVersion(cut2.shots.find((s) => s.id === again.shotId)!).media as { jobId: string };
    const [job2] = await db().select().from(schema.connectorJobs).where(eq(schema.connectorJobs.id, lost.jobId));
    await applyStep(service, db(), job2!, { state: "failed", error: "the provider rejected the prompt", retryable: false });
    const fallback = defaultRoute(VIDEO_SLOTS.video).fallback!.connector;
    view = await videoView(db(), campaign, null, store);
    expect(currentVersion(view.cut.timeline.shots.find((s) => s.id === again.shotId)!)).toMatchObject({ connector: fallback, mode: "sandbox", media: { kind: "sandbox" } });
  });
});
