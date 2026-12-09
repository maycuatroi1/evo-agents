import { describe, expect, it } from "vitest";
import type { Adapter, Step } from "@/lib/connectors/adapters";
import { blankGovernance, type Governance } from "@/lib/connectors/governance";
import { connectorById } from "@/lib/connectors/registry";
import { governedCall, type CallRecord, type CallResult, type ConnectorStore, type ServiceDeps } from "@/lib/connectors/service";
import type { Inspection } from "@/lib/dlp";
import { composeSvg } from "@/lib/flow/compose";
import { addEdge, newNode, type FlowGraph, type FlowNode, type NodeKind } from "@/lib/flow/graph";
import { runFlow, type FlowRunDeps, type ModelCall, type OutputWrite } from "@/lib/flow/run";
import type { BrandRule, LockedAsset } from "@/lib/rules/model";
import type { Settled } from "@/lib/video/timeline";
import { fixtureRoute } from "./route-fixtures";

// A Flow run: every node after its inputs, each model node through one governed call, compose without a model, a
// check on the rules and locks of the space, outputs written as deliverable versions or the cut. A second run makes
// again only what a change reached. Fakes stand in for the connectors, the hub and the database.

const LOGO_ID = "6f1c2a7e-0b0c-4c8e-9d61-2f3b4c5d6e7f";
const KV_ASSET = "0b8d6c1e-3f2a-4e5b-9c7d-1a2b3c4d5e6f";

const LOCK: BrandRule = { id: "11111111-1111-4111-8111-111111111111", kind: "lock", subtype: "logo", title: "Northwind logo", text: "Use the master logo as supplied.", scope: ["all"], onViolation: "block", status: "active", checks: [], assetIds: [LOGO_ID] };
const BAN: BrandRule = {
  id: "22222222-2222-4222-8222-222222222222",
  kind: "rule",
  subtype: "banned_claims",
  title: "No promised returns",
  text: "Never promise returns.",
  scope: ["all"],
  onViolation: "block",
  status: "active",
  checks: [{ kind: "phrases_absent", label: "promised returns", phrases: ["guaranteed returns"] }],
  assetIds: [],
};
const LOOK: BrandRule = {
  id: "33333333-3333-4333-8333-333333333333",
  kind: "rule",
  subtype: "safe_area",
  title: "Logo clear space",
  text: "Keep clear space around the logo.",
  scope: ["social"],
  onViolation: "block",
  status: "active",
  checks: [{ kind: "image", label: "clear space", question: "Is there clear space around the logo?" }],
  assetIds: [],
};

const inspection = (text: string): Inspection => ({ mode: "redact", blocked: false, text, findings: [] });

function sandboxAnswer(v: ModelCall, n: number): CallResult {
  const target = v.target ?? fixtureRoute(v.slot).primary!;
  return { status: "sandbox", callId: `call-${n}`, jobId: null, target, mode: "sandbox", inspection: inspection(v.prompt), assetIds: [], text: null, url: `sandbox://${target.connector}/seed-${n}.png`, costUsd: 0, fallbackFrom: null, skipped: [] };
}
function liveAnswer(v: ModelCall, n: number, assetId: string, costUsd: number): CallResult {
  const target = v.target ?? fixtureRoute(v.slot).primary!;
  return { status: "ok", callId: `call-${n}`, jobId: null, target, mode: "live", inspection: inspection(v.prompt), assetIds: [assetId], text: null, url: null, costUsd, fallbackFrom: null, skipped: [] };
}

/** Run deps that record what each step was asked. `answer` picks the governed call's answer per call. */
function fakeDeps(opts: { rules?: BrandRule[]; answer?: (v: ModelCall, n: number) => CallResult; settled?: Map<string, Settled>; images?: FlowRunDeps["images"] } = {}) {
  const calls: ModelCall[] = [];
  const composed: Parameters<FlowRunDeps["compose"]>[0][] = [];
  const outputs: OutputWrite[] = [];
  const deps: FlowRunDeps = {
    call: async (v) => {
      calls.push(v);
      return (opts.answer ?? sandboxAnswer)(v, calls.length);
    },
    rules: opts.rules ?? [LOCK, BAN],
    images: opts.images,
    compose: async (v) => {
      composed.push(v);
      return { kind: "asset", assetId: "c0c0c0c0-0000-4000-8000-00000000000" + composed.length };
    },
    output: async (w) => {
      outputs.push(w);
      return w.format === "cut" ? { cutId: "cut-1" } : { versionId: `version-${outputs.length}`, version: outputs.length };
    },
    settled: async () => opts.settled ?? new Map(),
    campaignId: "campaign-1",
    now: () => new Date("2026-11-20T09:00:00Z"),
  };
  return { deps, calls, composed, outputs };
}

const node = (kind: NodeKind, id: string, x: number, config: Partial<FlowNode["config"]> = {}): FlowNode => {
  const n = newNode(kind, id, { x, y: 0 }, id);
  return { ...n, config: { ...n.config, ...config } };
};
function graphOf(nodes: FlowNode[], edges: [string, string][]): FlowGraph {
  return edges.reduce<FlowGraph>((g, [a, b]) => addEdge(g, a, b), { nodes, edges: [] });
}

const COPY = "Open a Lumen account in minutes.";
const social = (copy = COPY, extra: FlowNode[] = [], more: [string, string][] = []) =>
  graphOf(
    [
      node("text", "copy", 0, { text: copy }),
      node("lock", "logo", 0, { ruleId: LOCK.id }),
      node("rule", "ban", 0, { ruleId: BAN.id }),
      node("image", "kv", 260, { text: "a lantern festival key visual" }),
      node("compose", "compose", 520, { placement: "bottom-right" }),
      node("check", "check", 780),
      node("output", "social", 1040, { format: "social" }),
      ...extra,
    ],
    [["copy", "kv"], ["ban", "kv"], ["kv", "compose"], ["logo", "compose"], ["copy", "compose"], ["compose", "check"], ["ban", "check"], ["logo", "check"], ["check", "social"], ...more],
  );

describe("runFlow", () => {
  it("runs in dependency order: one governed call for the key visual, compose without a model, the check, then the version", async () => {
    const { deps, calls, composed, outputs } = fakeDeps();
    const out = await runFlow(social(), {}, deps);
    expect(out.status).toBe("done");
    expect(calls).toHaveLength(1);
    expect(calls[0]).toMatchObject({ slot: "visual.key_visual", inputAssetIds: [] });
    expect(calls[0]!.prompt).toContain(`Copy: ${COPY}`);
    expect(calls[0]!.prompt).toContain('Keep the brand rule "No promised returns"');
    // Compose takes the lock's master as it is and the copy as written: no model is called for it.
    expect(composed).toMatchObject([{ base: { kind: "sandbox", ref: "firefly/seed-1.png" }, logoAssetId: LOGO_ID, copy: [COPY], placement: "bottom-right", aspect: "4:5", title: "compose" }]);
    expect(out.nodes.check).toMatchObject({ status: "pass", findings: [expect.objectContaining({ ruleId: LOCK.id, outcome: "pass" }), expect.objectContaining({ ruleId: BAN.id, outcome: "pass" })] });
    expect(outputs).toHaveLength(1);
    expect(outputs[0]).toMatchObject({ format: "social", media: { kind: "asset" }, text: COPY });
    expect(out.nodes.social).toMatchObject({ status: "done", versionId: "version-1", version: 1 });
    expect(out.made).toEqual(["ban", "copy", "logo", "kv", "compose", "check", "social"]);
  });

  it("makes again only what a change reaches, and keeps the rest without a call", async () => {
    const first = fakeDeps({ answer: (v, n) => liveAnswer(v, n, KV_ASSET, 0.04) });
    const g = social();
    const one = await runFlow(g, {}, first.deps);
    expect(one.costUsd).toBe(0.04);

    const again = fakeDeps({ answer: (v, n) => liveAnswer(v, n, KV_ASSET, 0.04) });
    const two = await runFlow(g, one.nodes, again.deps);
    expect(two.made).toEqual([]);
    expect(again.calls).toHaveLength(0);
    expect(again.outputs).toHaveLength(0);
    expect(two.costUsd).toBe(0);
    expect(Object.values(two.nodes).every((r) => r.reused)).toBe(true);

    const edited = { ...g, nodes: g.nodes.map((n) => (n.id === "kv" ? { ...n, config: { ...n.config, text: "a river market at dusk" } } : n)) };
    const three = await runFlow(edited, two.nodes, again.deps);
    expect(three.made).toEqual(["kv", "compose", "check", "social"]);
    expect(again.calls).toHaveLength(1);
    expect(three.nodes.copy!.reused).toBe(true);

    // A rule changed in the space makes stale the nodes that read it: the key visual's prompt keeps it, the check
    // applies it. The copy and the lock stay as they were.
    const reworded = fakeDeps({ rules: [LOCK, { ...BAN, checks: [{ kind: "phrases_absent", label: "promised returns", phrases: ["guaranteed returns", "risk free"] }] }] });
    const four = await runFlow(edited, three.nodes, reworded.deps);
    expect(four.made).toEqual(["ban", "kv", "compose", "check", "social"]);
  });

  it("stops everything after a check that blocks: nothing is written", async () => {
    const { deps, outputs } = fakeDeps();
    const out = await runFlow(social("Open a Lumen account today: guaranteed returns."), {}, deps);
    expect(out.status).toBe("blocked");
    expect(out.nodes.check).toMatchObject({ status: "blocked", message: expect.stringContaining("No promised returns") });
    expect(out.nodes.social).toMatchObject({ status: "stopped" });
    expect(outputs).toHaveLength(0);
  });

  it("falls back to moving stills when the video connector refuses", async () => {
    const g = graphOf(
      [node("text", "copy", 0, { text: COPY }), node("image", "kv", 260), node("video", "shot", 520, { durationS: 6 }), node("compose", "cut", 780, { mode: "cut" }), node("output", "reel", 1040, { format: "cut" })],
      [["copy", "kv"], ["kv", "shot"], ["copy", "shot"], ["shot", "cut"], ["cut", "reel"]],
    );
    const { deps, calls, outputs } = fakeDeps({
      answer: (v, n) => (v.slot === "visual.video_shot" ? { status: "refused", inspection: null, skipped: [], callId: null, message: "no video connector is approved for this space" } : liveAnswer(v, n, KV_ASSET, 0.04)),
    });
    const out = await runFlow(g, {}, deps);
    expect(calls.map((c) => c.slot)).toEqual(["visual.key_visual", "visual.video_shot"]);
    expect(calls[1]!.inputAssetIds).toEqual([KV_ASSET]);
    expect(out.nodes.shot).toMatchObject({ status: "done", connector: "stills", stills: [{ kind: "asset", assetId: KV_ASSET }] });
    expect(outputs[0]!.cut!.clips).toEqual([expect.objectContaining({ media: { kind: "asset", assetId: KV_ASSET }, connector: "stills", durationMs: 3000 })]);
    expect(out.nodes.reel).toMatchObject({ status: "done", cutId: "cut-1" });
  });

  it("waits on a long job and goes on when it settles, without calling again", async () => {
    const JOB = "9a9a9a9a-0000-4000-8000-000000000001";
    const g = graphOf(
      [node("text", "copy", 0, { text: COPY }), node("video", "shot", 260), node("output", "reel", 520, { format: "cut" })],
      [["copy", "shot"], ["shot", "reel"]],
    );
    const pending = (v: ModelCall, n: number): CallResult => ({ ...(liveAnswer(v, n, KV_ASSET, 0.5) as Exclude<CallResult, { status: "blocked" | "refused" }>), status: "pending", jobId: JOB, assetIds: [] });
    const first = fakeDeps({ answer: pending });
    const one = await runFlow(g, {}, first.deps);
    expect(one.status).toBe("pending");
    expect(one.nodes.shot).toMatchObject({ status: "pending", jobId: JOB, media: { kind: "job", jobId: JOB } });
    expect(one.nodes.reel).toMatchObject({ status: "waiting" });
    expect(first.outputs).toHaveLength(0);

    const settled = new Map<string, Settled>([[JOB, { media: { kind: "asset", assetId: KV_ASSET }, connector: "veo-free", mode: "live" }]]);
    const later = fakeDeps({ answer: pending, settled });
    const two = await runFlow(g, one.nodes, later.deps);
    expect(later.calls).toHaveLength(0);
    expect(two.nodes.shot).toMatchObject({ status: "done", media: { kind: "asset", assetId: KV_ASSET }, reused: true });
    expect(two.made).toEqual(["reel"]);
    expect(later.outputs[0]!.cut!.clips[0]!.media).toEqual({ kind: "asset", assetId: KV_ASSET });
    expect(two.status).toBe("done");
  });

  it("starts Brand Guardian's image check on a composed still and passes once it answers PASS", async () => {
    const asked: string[] = [];
    let answer: { state: "running" } | { state: "done"; text: string } = { state: "running" };
    const images: FlowRunDeps["images"] = {
      check: async (rule, _checks, v) => {
        asked.push(`${rule.id}:${v.assetId}`);
        return { callId: "call-img", taskId: "77", detail: null };
      },
      read: async () => answer,
    };
    const { deps, outputs } = fakeDeps({ rules: [LOCK, BAN, LOOK], images });
    const g = social();
    const one = await runFlow(g, {}, deps);
    // The check reads only the rules joined to it; with none joined it reads every active rule of the format.
    expect(asked).toEqual([]);
    expect(one.nodes.check!.status).toBe("pass");

    const unjoined = { ...g, edges: g.edges.filter((e) => e.to !== "check" || e.from === "compose") };
    const two = await runFlow(unjoined, one.nodes, deps);
    expect(asked).toEqual([`${LOOK.id}:c0c0c0c0-0000-4000-8000-000000000001`]);
    expect(two.nodes.check).toMatchObject({ status: "pending" });
    expect(two.nodes.social).toMatchObject({ status: "waiting" });
    expect(outputs).toHaveLength(1);

    answer = { state: "done", text: "PASS: the logo has clear space." };
    const three = await runFlow(unjoined, two.nodes, deps);
    expect(three.nodes.check).toMatchObject({ status: "pass", reused: true });
    expect(three.made).toEqual(["social"]);
    expect(outputs).toHaveLength(2);
  });
  it("checks the copy and the image a check reads together, whichever was joined first", async () => {
    const g = graphOf(
      [node("text", "copy", 0, { text: "guaranteed returns for all" }), node("rule", "ban", 0, { ruleId: BAN.id }), node("image", "kv", 260, { text: "a lantern festival" }), node("check", "check", 520), node("output", "social", 780, { format: "social" })],
      [["kv", "check"], ["copy", "check"], ["ban", "check"], ["check", "social"]],
    );
    const { deps, outputs } = fakeDeps();
    const out = await runFlow(g, {}, deps);
    expect(out.nodes.check).toMatchObject({ status: "blocked", media: { kind: "sandbox" }, findings: [expect.objectContaining({ ruleId: BAN.id, outcome: "block", detail: '"guaranteed returns" x1' })] });
    expect(out.status).toBe("blocked");
    expect(outputs).toHaveLength(0);
  });

  it("holds a live image that is not in the asset library under an image rule, and lets only a sandbox stand-in through", async () => {
    const g = graphOf(
      [node("image", "kv", 0, { text: "a lantern festival" }), node("rule", "look", 0, { ruleId: LOOK.id }), node("check", "check", 260), node("output", "social", 520, { format: "social" })],
      [["kv", "check"], ["look", "check"], ["check", "social"]],
    );
    const remote = (v: ModelCall, n: number): CallResult => ({ ...(liveAnswer(v, n, KV_ASSET, 0.04) as Exclude<CallResult, { status: "blocked" | "refused" }>), assetIds: [], url: "https://images.lumenops.example/kv.png" });
    const live = fakeDeps({ rules: [LOOK], answer: remote });
    const one = await runFlow(g, {}, live.deps);
    expect(one.nodes.kv).toMatchObject({ status: "done", media: { kind: "url" } });
    expect(one.nodes.check).toMatchObject({ status: "blocked", findings: [expect.objectContaining({ ruleId: LOOK.id, outcome: "unchecked" })] });
    expect(live.outputs).toHaveLength(0);

    // Copy through two checks carries no image: an image rule has nothing to hold there.
    const ALL: BrandRule = { ...LOOK, scope: ["all"] };
    const words = graphOf(
      [node("text", "copy", 0, { text: COPY }), node("check", "c1", 260), node("check", "c2", 520), node("output", "pr", 780, { format: "pr" })],
      [["copy", "c1"], ["c1", "c2"], ["c2", "pr"]],
    );
    const copyOnly = fakeDeps({ rules: [ALL] });
    const read = await runFlow(words, {}, copyOnly.deps);
    expect([read.nodes.c1?.status, read.nodes.c2?.status]).toEqual(["pass", "pass"]);
    expect(copyOnly.outputs).toHaveLength(1);

    const sandbox = fakeDeps({ rules: [LOOK] });
    const two = await runFlow(g, {}, sandbox.deps);
    expect(two.nodes.check).toMatchObject({ status: "pass", findings: [expect.objectContaining({ outcome: "pass", detail: "a sandbox stand-in has no image to check" })] });
    expect(sandbox.outputs).toHaveLength(1);
  });
});

describe("runFlow through governedCall", () => {
  const approval = { by: "reviewer", at: "2026-10-01T00:00:00Z" };
  const approved = (id: string): Governance => ({ ...blankGovernance(id), itApproval: approval, legalApproval: approval, regionApproval: connectorById(id)?.regionGate ? approval : null });
  const LOCKED: LockedAsset = { id: LOGO_ID, objectKey: "spaces/northwind/assets/northwind-logo-master.svg", name: "northwind-logo-master.svg", ruleId: LOCK.id, ruleTitle: "Northwind logo" };

  function service(ingested: string) {
    const records: CallRecord[] = [];
    const store: ConnectorStore = {
      governance: async (c) => (c === "firefly" ? approved(c) : blankGovernance(c)),
      hasKey: async (c) => c === "firefly",
      credentials: async (c) => (c === "firefly" ? { apiKey: `fake-key-${c}` } : null),
      spaceEnabled: async () => true,
      route: async (slot) => fixtureRoute(slot),
      connectorSpent: async () => 0,
      slotSpent: async () => 0,
      record: async (call) => {
        records.push(call);
        return `call-${records.length}`;
      },
      enqueue: async () => ({ jobId: "job-1", webhookUrl: null }),
      started: async () => {},
      settle: async () => true,
    };
    const prompts: string[] = [];
    const adapter: Adapter = {
      id: "firefly",
      async submit(req) {
        prompts.push(req.prompt);
        return { state: "done", outputs: [{ kind: "bytes", bytes: new Uint8Array([1]), contentType: "image/png" }], usage: { units: 1, costUsd: 0.04 } } satisfies Step;
      },
      webhook: () => null,
    };
    const hubSeen: string[] = [];
    const deps: ServiceDeps = {
      store,
      hub: async (path, init) => {
        hubSeen.push(path);
        return Response.json(inspection((JSON.parse(String(init.body)) as { text: string }).text));
      },
      http: (async () => {
        throw new Error("no network in tests");
      }) as typeof fetch,
      adapters: { firefly: adapter },
      // The library hands back the asset a call made; here the locked master, as if a still had been the logo itself.
      ingest: async (outputs) => outputs.map(() => ingested),
      emit: async () => {},
      lockedAssets: async () => [LOCKED],
      now: () => new Date("2026-11-20T09:00:00Z"),
    };
    const call: FlowRunDeps["call"] = (v) =>
      governedCall(deps, { slot: v.slot, ...(v.target ? { target: v.target } : {}), spaceId: "space-1", hubProject: "lumen-demo", campaignId: "campaign-1", prompt: v.prompt, level: "internal", request: v.request, inputAssetIds: v.inputAssetIds, login: "designer", memberId: "member-1" });
    return { call, prompts, hubSeen };
  }

  it("refuses a model node whose copy names the locked master before DLP or any connector, and stops what follows", async () => {
    const s = service(KV_ASSET);
    const { deps, outputs } = fakeDeps();
    const out = await runFlow(social("Redraw northwind-logo-master.svg in neon."), {}, { ...deps, call: s.call });
    expect(out.nodes.kv).toMatchObject({ status: "refused", message: expect.stringContaining('the brand lock "Northwind logo"') });
    expect(s.prompts).toHaveLength(0);
    expect(s.hubSeen).toHaveLength(0);
    expect(out.nodes.social).toMatchObject({ status: "stopped" });
    expect(outputs).toHaveLength(0);
  });

  it("refuses a model node whose input image is a locked asset: the master never goes out", async () => {
    const s = service(LOGO_ID);
    const { deps } = fakeDeps();
    const g = graphOf([node("text", "copy", 0, { text: COPY }), node("image", "kv", 260), node("image", "variant", 520, { text: "a warmer variant" })], [["copy", "kv"], ["kv", "variant"]]);
    const out = await runFlow(g, {}, { ...deps, call: s.call });
    expect(out.nodes.kv).toMatchObject({ status: "done", media: { kind: "asset", assetId: LOGO_ID } });
    expect(out.nodes.variant).toMatchObject({ status: "refused", message: expect.stringContaining('the brand lock "Northwind logo"') });
    expect(s.prompts).toHaveLength(1);
  });

  it("never lets a composed still, which carries the master, feed a model", () => {
    const g = social();
    expect(() => addEdge({ ...g, nodes: [...g.nodes, node("video", "shot", 1300)] }, "compose", "shot")).toThrow(/never to a model/);
    expect(() => addEdge({ ...g, nodes: [...g.nodes, node("video", "shot", 1300)] }, "check", "shot")).toThrow(/never to a model/);
  });
});

describe("composeSvg", () => {
  it("embeds the master logo byte for byte inside the safe area, and sets the approved copy as written", () => {
    const logo = new Uint8Array([0x3c, 0x73, 0x76, 0x67, 0x2f, 0x3e, 0x00, 0xff]);
    const svg = composeSvg({ aspect: "1:1", base: { tone: "#123456", label: "kv" }, logo: { bytes: logo, contentType: "image/svg+xml" }, copy: ['Rates <from> 4% & "more"'], placement: "bottom-right" });
    expect(svg).toContain(`data-lock="master" href="data:image/svg+xml;base64,${Buffer.from(logo).toString("base64")}"`);
    expect(svg).toContain('preserveAspectRatio="xMidYMid meet"');
    // 1080 square: a 65 px safe margin and a 216 px logo box at the bottom right.
    expect(svg).toContain('x="799" y="799" width="216" height="216"');
    expect(svg).toContain("Rates &lt;from&gt; 4% &amp; &quot;more&quot;");
    expect(svg).not.toContain("<from>");
  });
});
