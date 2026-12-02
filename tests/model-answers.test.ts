import { describe, expect, it, vi } from "vitest";
import { MIN_REPEAT, clusterSignals, type Signal } from "@/lib/curator/loop";
import { checkGroups, groupSignals } from "@/lib/curator/model";
import type { HubCall } from "@/lib/dlp";
import { emptyGraph } from "@/lib/flow/graph";
import { checkModelProposals, proposeFlow } from "@/lib/flow/model";
import { propose, type ProposeContext } from "@/lib/flow/proposals";
import { translator } from "@/lib/i18n";
import type { GraphView, KgEvent } from "@/lib/kg/explore";
import { checkGraphAnswer, graphAnswer, graphTask } from "@/lib/kg/model";
import { answerLine, answeredText, askModel, lastJson, profileOf } from "@/lib/model/answer";
import type { BrandRule } from "@/lib/rules/model";
import { parseVideoCommand } from "@/lib/video/commands";
import { checkVideoCommand, readVideoCommand } from "@/lib/video/model";
import { addShot, emptyTimeline, type ShotVersion, type Timeline } from "@/lib/video/timeline";
import { audioUrlOf, barHeights, decodePeaks, peaks } from "@/lib/video/waveform";

// Four parts answer by model through a hub task run of the space's project, under the space's crew or Curator profile,
// after the DLP step: the Flow canvas's proposals, the Video screen's chat, the Graph agent's answer and the Curator's
// grouping. The rule readers answer when there is no hub project, the call fails or runs out of time, or the answer
// fails its schema, and each answer says which path it took. These tests drive a fake hub: no test calls a real one.

const t = translator("en");

interface FakeHub {
  hub: HubCall;
  calls: { path: string; method: string; body: Record<string, unknown> | null }[];
}

/** A fake hub: the DLP inspection, the task-run start and its polls. `states` are the polls' answers in order. */
function fakeHub(opts: { output?: string; states?: string[]; blocked?: boolean; startStatus?: number; profile404?: boolean; redact?: (s: string) => string } = {}): FakeHub {
  const calls: FakeHub["calls"] = [];
  const states = [...(opts.states ?? ["running", "done"])];
  const hub = vi.fn(async (path: string, init: RequestInit) => {
    const body = init.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null;
    calls.push({ path, method: init.method ?? "GET", body });
    if (path.endsWith("/dlp/inspect")) {
      const text = String(body!.text);
      return Response.json({ mode: opts.blocked ? "block" : "redact", blocked: !!opts.blocked, text: opts.redact ? opts.redact(text) : text, findings: [] });
    }
    if (path.endsWith("/task-runs") && init.method === "POST") {
      if (opts.profile404 && body!.profile) return new Response("no such profile", { status: 404 });
      if (opts.startStatus) return new Response("no", { status: opts.startStatus });
      return Response.json({ task_id: 7 });
    }
    if (/\/task-runs\/7$/.test(path)) {
      const state = states.length > 1 ? states.shift()! : states[0]!;
      return Response.json({ state, output: state === "done" ? (opts.output ?? "") : null });
    }
    return new Response("unknown", { status: 500 });
  });
  return { hub, calls };
}

/** A clock that moves on with every wait, so a timeout runs without real time. */
function clock() {
  let ms = 0;
  return { now: () => ms, sleep: async (d: number) => void (ms += d) };
}

const base = (h: FakeHub | null, project: string | null = "acme") => ({ hub: h?.hub ?? null, project, spaceSlug: "northwind", ...clock(), pollMs: 1000, timeoutMs: 10_000 });
const ask = <T>(h: FakeHub | null, check: (j: unknown) => T | null, project: string | null = "acme") =>
  askModel<T>({ ...base(h, project), who: "lead", title: "x", task: "the task", check });

describe("asking the model through the hub", () => {
  it("inspects the task under the DLP policy, then starts a task run of the space's crew profile and reads its JSON", async () => {
    const h = fakeHub({ output: 'Thinking...\n```json\n{"ok": 1}\n```', redact: (s) => s.replace("secret", "[redacted]") });
    const onStart = vi.fn();
    const out = await askModel({ ...base(h), who: "producer", title: "Producer", task: "a secret task", check: (j) => j as { ok: number }, onStart });
    expect(out).toMatchObject({ ok: true, value: { ok: 1 }, by: { path: "model", taskId: "7" } });
    expect(onStart).toHaveBeenCalledWith("7");
    expect(h.calls.map((c) => `${c.method} ${c.path}`)).toEqual([
      "POST /v1/projects/acme/dlp/inspect",
      "POST /v1/projects/acme/task-runs",
      "GET /v1/projects/acme/task-runs/7",
      "GET /v1/projects/acme/task-runs/7",
    ]);
    // What leaves is the text the policy gave back, under the space's Producer profile.
    expect(h.calls[1]!.body).toMatchObject({ task: "a [redacted] task", title: "Producer", profile: profileOf("northwind", "producer") });
  });

  it("runs under the project's default profile when the space's crew is not synced", async () => {
    const h = fakeHub({ output: '{"ok": true}', states: ["done"], profile404: true });
    const out = await ask(h, (j) => j);
    expect(out.ok).toBe(true);
    const starts = h.calls.filter((c) => c.path.endsWith("/task-runs"));
    expect(starts).toHaveLength(2);
    expect(starts[1]!.body).not.toHaveProperty("profile");
  });

  it("falls back to the rules with a reason: no project, blocked, refused, failed, timed out, invalid", async () => {
    expect((await ask(fakeHub(), (j) => j, null)).by).toEqual({ path: "rules", reason: "no_project" });
    expect((await ask(null, (j) => j)).by).toEqual({ path: "rules", reason: "no_project" });

    const blocked = fakeHub({ blocked: true });
    expect((await ask(blocked, (j) => j)).by).toMatchObject({ path: "rules", reason: "blocked" });
    // A blocked task never reaches a task run.
    expect(blocked.calls.some((c) => c.path.includes("task-runs"))).toBe(false);

    expect((await ask(fakeHub({ startStatus: 503 }), (j) => j)).by).toMatchObject({ path: "rules", reason: "failed" });
    expect((await ask(fakeHub({ states: ["running", "failed"] }), (j) => j)).by).toMatchObject({ path: "rules", reason: "failed" });
    expect((await ask(fakeHub({ states: ["running"] }), (j) => j)).by).toMatchObject({ path: "rules", reason: "timeout" });
    expect((await ask(fakeHub({ output: "no json here" }), (j) => j)).by).toMatchObject({ path: "rules", reason: "invalid" });
    expect((await ask(fakeHub({ output: '{"a": 1}' }), () => null)).by).toMatchObject({ path: "rules", reason: "invalid" });
    expect(
      (
        await ask(fakeHub({ output: '{"a": 1}' }), () => {
          throw new Error("bad");
        })
      ).by,
    ).toMatchObject({ path: "rules", reason: "invalid" });
  });

  it("reads the last JSON of an output: a fenced block first, else the last balanced value", () => {
    expect(lastJson('```json\n{"a": 1}\n```\ntext\n```json\n{"a": 2}\n```')).toEqual({ a: 2 });
    expect(lastJson('I think {"a": "x } y"} and then {"b": [1, {"c": 2}]} done')).toEqual({ b: [1, { c: 2 }] });
    expect(lastJson('{"a": 1} then {not json}')).toEqual({ a: 1 });
    expect(lastJson("nothing")).toBeUndefined();
    expect(lastJson(null)).toBeUndefined();
  });

  it("says which path answered, in the person's language", () => {
    expect(answeredText({ path: "model", taskId: "7", ms: 2400 }, t)).toContain("7");
    expect(answerLine({ path: "model", taskId: "7", ms: 2400 }, t)).toMatchObject({ tool: "hub.task_run", tone: "ok" });
    expect(answerLine({ path: "rules", reason: "timeout" }, t)).toMatchObject({ tool: "rules.reader", tone: "warn" });
    expect(answeredText({ path: "rules", reason: "timeout" }, t)).toContain(t("answer.reason.timeout"));
    expect(answeredText({ path: "rules", reason: "no_project" }, translator("vi"))).not.toBe(answeredText({ path: "rules", reason: "no_project" }, t));
  });
});

// The Flow canvas.

const BAN: BrandRule = { id: "22222222-2222-4222-8222-222222222222", kind: "rule", subtype: "banned_claims", title: "No promised returns", text: "Never promise returns.", scope: ["all"], onViolation: "block", status: "active", checks: [{ kind: "phrases_absent", label: "promised returns", phrases: ["guaranteed returns"] }], assetIds: [] };
let n = 0;
const flowCtx = (): ProposeContext => ({ graph: emptyGraph(), rules: [BAN], t, newId: () => `m${++n}` });

const flowAnswer = {
  proposals: [
    {
      agent: "lead",
      message: "Copy, a key visual and a check.",
      add: {
        nodes: [
          { ref: "copy", kind: "text", title: "Copy" },
          { ref: "kv", kind: "image", title: "Key visual" },
          { ref: "ban", kind: "rule", title: "No promised returns", config: { ruleId: BAN.id } },
        ],
        edges: [
          { from: "copy", to: "kv" },
          { from: "ghost", to: "kv" },
        ],
      },
    },
  ],
};

describe("the crew's proposals on the Flow canvas", () => {
  it("checks the model's proposals: fresh ids, known refs only, rules of the space only", () => {
    const ps = checkModelProposals(flowAnswer, flowCtx())!;
    expect(ps).toHaveLength(1);
    const p = ps[0]!;
    expect(p.ops.add.nodes.map((x) => x.kind)).toEqual(["text", "image", "rule"]);
    expect(p.ops.add.nodes.every((x) => x.id.startsWith("m"))).toBe(true);
    // The edge from a ref the answer never made is left out.
    expect(p.ops.add.edges).toHaveLength(1);
    const unknownRule = { proposals: [{ ...flowAnswer.proposals[0]!, add: { nodes: [{ ref: "r", kind: "rule", title: "x", config: { ruleId: "nope" } }], edges: [] } }] };
    expect(checkModelProposals(unknownRule, flowCtx())).toEqual([]);
    expect(checkModelProposals({ proposals: [{ agent: "nobody", message: "x" }] }, flowCtx())).toBeNull();
    expect(checkModelProposals({ nodes: [] }, flowCtx())).toBeNull();
  });

  it("answers by model when the space has a hub project, by the rules otherwise, and each proposal says which", async () => {
    const h = fakeHub({ output: JSON.stringify(flowAnswer) });
    const byModel = await proposeFlow("start a flow", flowCtx(), base(h));
    expect(byModel.by.path).toBe("model");
    expect(byModel.proposals[0]!.by).toEqual(byModel.by);
    expect(String(h.calls[1]!.body!.task)).toContain("start a flow");
    expect(h.calls[1]!.body).toMatchObject({ profile: profileOf("northwind", "lead") });

    const byRules = await proposeFlow("start a flow", flowCtx(), base(null, null));
    expect(byRules.by).toEqual({ path: "rules", reason: "no_project" });
    expect(byRules.proposals.map((p) => p.agent)).toEqual(propose("start a flow", flowCtx()).map((p) => p.agent));
    expect(byRules.proposals.every((p) => p.by?.path === "rules")).toBe(true);

    const invalid = await proposeFlow("start a flow", flowCtx(), base(fakeHub({ output: '{"proposals": "lots"}' })));
    expect(invalid.by).toMatchObject({ path: "rules", reason: "invalid" });
    expect(invalid.proposals.length).toBeGreaterThan(0);
  });
});

// The Video screen.

const version = (durationMs: number): ShotVersion => ({
  n: 1,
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
const cut = (...lengths: number[]): Timeline =>
  lengths.reduce((tl, ms, i) => addShot(tl, { id: `s${i + 1}`, title: `Shot ${i + 1}`, caption: `Caption ${i + 1}`, brief: `brief ${i + 1}`, version: version(ms) }), emptyTimeline());

describe("the crew's chat on the Video screen", () => {
  const tl = cut(4000, 5000);

  it("checks the model's operation against the cut", () => {
    expect(checkVideoCommand({ op: "extend", shot: 2, seconds: 2 }, tl)).toEqual({ op: "extend", shotId: "s2", ms: 2000 });
    expect(checkVideoCommand({ op: "replace", shot: 1, instruction: "warmer light" }, tl)).toEqual({ op: "replace", shotId: "s1", instruction: "warmer light" });
    expect(checkVideoCommand({ op: "voice", shots: [1, 2, 2] }, tl)).toEqual({ op: "voice", shotIds: ["s1", "s2"] });
    expect(checkVideoCommand({ op: "voice", shots: null }, tl)).toEqual({ op: "voice", shotIds: null });
    expect(checkVideoCommand({ op: "pin", at_s: 3.5, body: "logo too small" }, tl)).toEqual({ op: "pin", atMs: 3500, body: "logo too small" });
    // A shot the cut does not hold, a pin past its end, an unknown operation: refused.
    expect(checkVideoCommand({ op: "extend", shot: 3, seconds: 1 }, tl)).toBeNull();
    expect(checkVideoCommand({ op: "pin", at_s: 60, body: "x" }, tl)).toBeNull();
    expect(checkVideoCommand({ op: "delete_everything" }, tl)).toBeNull();
  });

  it("reads a message by model under Producer's profile, and by the rules when the model cannot", async () => {
    const h = fakeHub({ output: '{"op": "replace", "shot": 2, "instruction": "make the sky bluer"}' });
    const byModel = await readVideoCommand("the second shot needs a bluer sky", tl, 0, base(h));
    expect(byModel).toMatchObject({ command: { op: "replace", shotId: "s2" }, by: { path: "model" } });
    expect(h.calls[1]!.body).toMatchObject({ profile: profileOf("northwind", "producer") });

    const text = "extend shot 1 by 2 seconds";
    const failed = await readVideoCommand(text, tl, 0, base(fakeHub({ startStatus: 500 })));
    expect(failed.by).toMatchObject({ path: "rules", reason: "failed" });
    expect(failed.command).toEqual(parseVideoCommand(text, tl, 0));
  });
});

// The Graph agent.

const view: GraphView = {
  nodes: [
    { id: "Campaign:autumn", kind: "Campaign", name: "Autumn travel card", locked: false, space: "northwind", level: "internal" },
    { id: "Insight:fees", kind: "Insight", name: "Fear of hidden fees", locked: false, space: "northwind", level: "internal" },
    { id: "Research:secret", kind: "Research", name: "Locked research", locked: true, space: "northwind", level: "confidential" },
  ],
  edges: [{ id: "e1", src: "Campaign:autumn", rel: "uses", dst: "Insight:fees" }] as GraphView["edges"],
  seeds: ["Campaign:autumn"],
  cites: ["Campaign:autumn"],
  path: [],
  withheld: 1,
};
const events: KgEvent[] = [{ id: "kg1", tool: "kg.search", summary: "autumn", result: "2 nodes", ms: 20, cached: false, ok: true }];
const names = new Map([["northwind", "Northwind"]]);

describe("the Graph agent's answer", () => {
  it("sends the kg results and the visible nodes only, never a locked node", () => {
    const task = graphTask("what drives autumn?", view, events, names);
    expect(task).toContain("Campaign:autumn");
    expect(task).toContain("kg.search autumn: 2 nodes");
    expect(task).not.toContain("Research:secret");
    expect(task).not.toContain("Locked research");
  });

  it("checks the cites: visible nodes only, at least one when the graph found some", () => {
    expect(checkGraphAnswer({ answer: "It uses the fees insight.", cites: ["Campaign:autumn", "Insight:fees"] }, view)).toEqual({ answer: "It uses the fees insight.", cites: ["Campaign:autumn", "Insight:fees"] });
    expect(checkGraphAnswer({ answer: "x", cites: ["Research:secret"] }, view)).toBeNull();
    expect(checkGraphAnswer({ answer: "x", cites: ["Made:up"] }, view)).toBeNull();
    expect(checkGraphAnswer({ answer: "x", cites: [] }, view)).toBeNull();
    expect(checkGraphAnswer({ cites: ["Campaign:autumn"] }, view)).toBeNull();
  });

  it("answers by model under the Curator profile, by the rule reader when it times out", async () => {
    const h = fakeHub({ output: '{"answer": "Autumn rests on the fear of hidden fees.", "cites": ["Insight:fees"]}' });
    const byModel = await graphAnswer("what drives autumn?", view, events, t, names, base(h));
    expect(byModel).toMatchObject({ answer: "Autumn rests on the fear of hidden fees.", cites: ["Insight:fees"], by: { path: "model" } });
    expect(h.calls[1]!.body).toMatchObject({ profile: profileOf("northwind", "curator") });

    const late = await graphAnswer("what drives autumn?", view, events, t, names, base(fakeHub({ states: ["running"] })));
    expect(late.by).toMatchObject({ path: "rules", reason: "timeout" });
    expect(late.cites).toEqual(view.cites);
    expect(late.answer).toContain("Autumn travel card");
  });
});

// The Curator.

const C = "22222222-2222-4222-8222-222222222222";
const sig = (id: string, text: string): Signal => ({ source: "pin", id, campaignId: C, versionId: null, text });
const signals = [sig("a", "Drop 'guaranteed returns' please"), sig("b", "No guaranteed returns in the copy"), sig("c", "Logo is too small"), sig("d", "Make the logo bigger")];
const banned = [{ term: "guaranteed returns" }];

describe("the Curator's grouping of repeats", () => {
  it("checks the model's groups: known notes only, banned terms of the brain only, repeats only", () => {
    const groups = checkGroups(
      {
        patterns: [
          { kind: "banned", label: "Guaranteed Returns", signal_ids: ["a", "b"] },
          { kind: "topic", label: "logo size", signal_ids: ["c", "d", "d"] },
          { kind: "topic", label: "one-off", signal_ids: ["a"] },
        ],
      },
      signals,
      banned,
    )!;
    expect(groups.map((g) => [g.kind, g.label, g.count])).toEqual([
      ["banned", "guaranteed returns", 2],
      ["topic", "logo size", 2],
    ]);
    expect(groups.every((g) => g.count >= MIN_REPEAT)).toBe(true);
    expect(checkGroups({ patterns: [{ kind: "topic", label: "x y", signal_ids: ["zzz", "a"] }] }, signals, banned)).toBeNull();
    expect(checkGroups({ patterns: [{ kind: "banned", label: "free money", signal_ids: ["a", "b"] }] }, signals, banned)).toBeNull();
    expect(checkGroups({ patterns: [] }, signals, banned)).toEqual([]);
    expect(checkGroups([], signals, banned)).toBeNull();
  });

  it("groups by model under the Curator profile, by clusterSignals without a hub project", async () => {
    const h = fakeHub({ output: '{"patterns": [{"kind": "topic", "label": "logo size", "signal_ids": ["c", "d"]}]}' });
    const byModel = await groupSignals(signals, banned, base(h));
    expect(byModel.by.path).toBe("model");
    expect(byModel.patterns.map((p) => p.label)).toEqual(["logo size"]);
    expect(h.calls[1]!.body).toMatchObject({ profile: profileOf("northwind", "curator") });

    const byRules = await groupSignals(signals, banned, base(null, null));
    expect(byRules.by).toEqual({ path: "rules", reason: "no_project" });
    expect(byRules.patterns).toEqual(clusterSignals(signals, banned));
  });
});

// The Video waveform.

describe("the voice track's waveform", () => {
  it("is the loudest sample of each bar over every channel, scaled to the loudest", () => {
    const left = new Float32Array([0, 0.125, -0.5, 0.25, 0, 0, 0.25, -0.125]);
    const right = new Float32Array([0, 0.375, 0, 0, 0, 0, 0, 0]);
    expect(peaks([left, right], 4)).toEqual([0.75, 1, 0, 0.5]);
    expect(peaks([new Float32Array(8)], 4)).toEqual([0, 0, 0, 0]);
    expect(peaks([], 3)).toEqual([0, 0, 0]);
    expect(barHeights([0, 0.5, 1])).toEqual([6, 53, 100]);
  });

  it("decodes a line's real audio, and draws nothing made up when it has none", async () => {
    const samples = new Float32Array([0, 1, 0, -0.5]);
    const fetchFn = vi.fn(async () => new Response(new Uint8Array([1, 2, 3])));
    const decode = vi.fn(async (bytes: ArrayBuffer) => {
      expect(bytes.byteLength).toBe(3);
      return { numberOfChannels: 1, length: 4, getChannelData: () => samples };
    });
    expect(await decodePeaks("https://cdn.example/voice.mp3", 2, { fetch: fetchFn as unknown as typeof fetch, decode })).toEqual([1, 0.5]);
    expect(fetchFn).toHaveBeenCalledWith("https://cdn.example/voice.mp3");

    const missing = vi.fn(async () => new Response("gone", { status: 404 }));
    expect(await decodePeaks("https://cdn.example/x.mp3", 2, { fetch: missing as unknown as typeof fetch, decode })).toBeNull();
    const broken = async () => Promise.reject(new Error("not audio"));
    expect(await decodePeaks("https://cdn.example/x.mp3", 2, { fetch: fetchFn as unknown as typeof fetch, decode: broken })).toBeNull();

    const assetUrl = vi.fn(async (id: string) => `https://bucket.example/${id}`);
    expect(await audioUrlOf({ kind: "url", url: "https://a.example/v.mp3" }, assetUrl)).toBe("https://a.example/v.mp3");
    expect(await audioUrlOf({ kind: "asset", assetId: "6f1c2a7e-0b0c-4c8e-9d61-2f3b4c5d6e7f" }, assetUrl)).toBe("https://bucket.example/6f1c2a7e-0b0c-4c8e-9d61-2f3b4c5d6e7f");
    expect(await audioUrlOf({ kind: "sandbox", ref: "elevenlabs/x" }, assetUrl)).toBeNull();
  });
});
