import { randomUUID } from "node:crypto";
import type { AGUIEvent } from "@ag-ui/core";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import * as schema from "@/db/schema";
import { loadCampaign } from "@/lib/create/store";
import { messagesFrom } from "@/lib/agui/messages";
import { eventsOf, type ThreadRecord, type ThreadStore } from "@/lib/agui/store";
import { connector, type Connector } from "@/lib/ai/connectors";
import type { HubCall, Inspection } from "@/lib/dlp";
import { translator } from "@/lib/i18n";
import { storyboardShots, videoOps } from "@/lib/video/agent";
import { askCrew } from "@/lib/video/service";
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
  duckAmount,
  duckExpression,
  emptyTimeline,
  layout,
  moveShot,
  musicDbAt,
  musicEnvelope,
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

function spyConnectors() {
  const sent: { id: string; text: string }[] = [];
  const pick = (id: string): Connector | null => {
    const c = connector(id, {});
    if (!c) return null;
    return {
      ...c,
      async generate(text: string) {
        sent.push({ id, text });
        return c.generate(text);
      },
    };
  };
  return { pick, sent };
}

const clean = (text: string): Inspection => ({ mode: "redact", blocked: false, text, findings: [] });
let seq = 0;
const deps = (hub: HubCall, pick: (id: string) => Connector | null) => ({ hub, project: "lumen-studio", connector: pick, newId: () => `id-${++seq}`, now: () => new Date("2026-11-27T00:00:00Z") });

describe("the crew's operations through connectors, after DLP", () => {
  it("generates a shot with the masked prompt, through a video connector", async () => {
    const { hub, calls } = fakeHub((text) => ({ mode: "redact", blocked: false, text: text.replace("CIF 123456", "[REDACTED:cif]"), findings: [{ kind: "cif", count: 1 }] }));
    const { pick, sent } = spyConnectors();
    const r = await videoOps(deps(hub, pick)).generate(emptyTimeline(), { brief: "Customer CIF 123456 at the counter", aspect: "9:16" });
    expect(calls[0]).toMatch(/^\/v1\/projects\/lumen-studio\/dlp\/inspect /);
    expect(sent).toHaveLength(1);
    expect(["kling", "runway"]).toContain(sent[0]!.id);
    expect(sent[0]!.text).not.toContain("123456");
    const shot = r.timeline.shots[0]!;
    expect(shot.versions[0]).toMatchObject({ op: "generate", agent: "visual", mode: "sandbox", findings: [{ kind: "cif", count: 1 }] });
    expect(shot.versions[0]!.prompt).toContain("[REDACTED:cif]");
    expect(r.lines.map((l) => l.tool)).toEqual(["dlp.inspect", `${sent[0]!.id}.generate`]);
  });

  it("sends nothing to the connector when the policy blocks the prompt", async () => {
    const { hub } = fakeHub((text) => ({ mode: "block", blocked: true, text, findings: [{ kind: "account_number", count: 1 }] }));
    const { pick, sent } = spyConnectors();
    const t = cut(3000);
    const r = await videoOps(deps(hub, pick)).replace(t, { shotId: "s1", instruction: "show account 0123456789012" });
    expect(sent).toEqual([]);
    expect(r.timeline).toBe(t);
    expect(r.apply(t)).toBe(t);
    expect(r.blocked).toHaveLength(1);
    expect(r.lines[0]).toMatchObject({ tool: "dlp.inspect", result: "blocked", tone: "bad" });
  });

  it("extends and replaces a shot as new versions, applied to the cut as it is by then", async () => {
    const { hub } = fakeHub(clean);
    const { pick } = spyConnectors();
    const ops = videoOps(deps(hub, pick));
    const t = cut(3000, 2000);
    const ext = await ops.extend(t, { shotId: "s1", ms: 1500 });
    expect(ext.timeline.shots[0]!.durationMs).toBe(4500);
    expect(ext.timeline.shots[0]!.versions.map((v) => v.op)).toEqual(["generate", "extend"]);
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

  it("reads the captions through the voice connector and ducks the music under them", async () => {
    const { hub } = fakeHub(clean);
    const { pick, sent } = spyConnectors();
    const r = await videoOps(deps(hub, pick)).voice(cut(3000, 3000), { shotIds: null, voice: "warm" });
    expect(sent.map((s) => s.id)).toEqual(["elevenlabs", "elevenlabs"]);
    expect(r.agent).toBe("producer");
    expect(r.timeline.voice).toHaveLength(2);
    expect(r.lines.map((l) => l.tool)).toEqual(["dlp.inspect", "elevenlabs.tts", "dlp.inspect", "elevenlabs.tts", "audio.duck"]);
    expect(speechSegments(r.timeline)).toHaveLength(2);
  });

  it("refuses a connector that does not make the capability", async () => {
    const { hub } = fakeHub(clean);
    const { pick } = spyConnectors();
    await expect(videoOps(deps(hub, pick)).generate(emptyTimeline(), { brief: "x", aspect: "1:1", connector: "elevenlabs" })).rejects.toMatchObject({ status: 400 });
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
  }, 60_000);

  afterAll(async () => {
    await pool?.end();
    await adminPool?.query(`DROP DATABASE IF EXISTS ${scratch}`);
    await adminPool?.end();
  });

  it("builds the cut from the storyboard, voices it, pins a note, and the screen reads it all back", async () => {
    const campaign = (await loadCampaign(db(), campaignId))!;
    const { hub, calls } = fakeHub(clean);
    const { pick, sent } = spyConnectors();
    const { store, log } = memThread();
    const t = translator("en");
    const ctx = async () => ({ db: db(), campaign, cut: await ensureCut(db(), campaign, member), memberId: member, person: "lead", hub, connector: pick, thread: store as never, t });

    const built = await askCrew(await ctx(), { op: "build", text: "dựng từ storyboard" });
    expect(built.cut.revision).toBe(1);
    expect(sent).toHaveLength(3);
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
    expect(view.connectors.map((c) => c.id).sort()).toEqual(["elevenlabs", "kling", "runway"]);
    expect(view.renderReady).toBe(false);

    const chat = videoChat(messagesFrom(log));
    expect(chat.filter((m) => m.role === "agent").map((m) => m.text)).toEqual([
      "Built the cut: 3 shots from the storyboard.",
      "Voice-over ready: 2 lines, music ducked under them.",
      "Pinned at 00:02.5. The crew will pick it up on the next pass.",
    ]);
  });
});
