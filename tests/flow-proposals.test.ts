import { describe, expect, it } from "vitest";
import { FlowError, edgeType, emptyGraph, modelChoices, type FlowGraph } from "@/lib/flow/graph";
import { ProposalOps, applyOps, auditFlow, propose, starterFlow, type ProposeContext } from "@/lib/flow/proposals";
import { translator } from "@/lib/i18n";
import type { BrandRule } from "@/lib/rules/model";

// What the crew proposes on the Flow canvas: dashed nodes and edges the person adds or drops. Lead starts a flow,
// Producer adds a reel, Brand Guardian puts back a check, a lock or a blocking rule the flow leaves out.

const LOCK: BrandRule = { id: "11111111-1111-4111-8111-111111111111", kind: "lock", subtype: "logo", title: "Northwind logo", text: "Use the master logo as supplied.", scope: ["all"], onViolation: "block", status: "active", checks: [], assetIds: ["6f1c2a7e-0b0c-4c8e-9d61-2f3b4c5d6e7f"] };
const BAN: BrandRule = { id: "22222222-2222-4222-8222-222222222222", kind: "rule", subtype: "banned_claims", title: "No promised returns", text: "Never promise returns.", scope: ["all"], onViolation: "block", status: "active", checks: [{ kind: "phrases_absent", label: "promised returns", phrases: ["guaranteed returns"] }], assetIds: [] };
const TONE: BrandRule = { ...BAN, id: "33333333-3333-4333-8333-333333333333", title: "Plain words", onViolation: "warn" };
const DRAFT: BrandRule = { ...BAN, id: "44444444-4444-4444-8444-444444444444", title: "Draft rule", status: "draft" };

// Ids run on across contexts, the way the server's random ids never meet one already on the canvas.
let n = 0;
function ctxOf(graph: FlowGraph, rules: BrandRule[] = [LOCK, BAN, TONE, DRAFT], locale: "en" | "vi" = "en"): ProposeContext {
  return { graph, rules, t: translator(locale), newId: () => `p${++n}` };
}

/** The graph with every proposal applied, as the person would add them one by one. */
const accept = (g: FlowGraph, ...ops: ProposalOps[]) => ops.reduce((acc, o) => applyOps(acc, o).graph, g);

describe("flow proposals", () => {
  it("starts an empty canvas with Lead's flow: copy, lock, blocking rules, key visual, compose, check, social", () => {
    const p = starterFlow(ctxOf(emptyGraph()));
    expect(p.agent).toBe("lead");
    expect(ProposalOps.safeParse(p.ops).success).toBe(true);
    expect(p.ops.add.nodes.map((n) => n.kind)).toEqual(["text", "lock", "rule", "image", "compose", "check", "output"]);
    // Only the active blocking rules: the warning and the draft stay out.
    expect(p.ops.add.nodes.filter((n) => n.kind === "rule").map((n) => n.config.ruleId)).toEqual([BAN.id]);
    const { graph, dropped } = applyOps(emptyGraph(), p.ops);
    expect(dropped).toEqual([]);
    const lock = graph.nodes.find((n) => n.kind === "lock")!;
    const compose = graph.nodes.find((n) => n.kind === "compose")!;
    // The lock goes to compose only, never to the key visual's model.
    expect(graph.edges.filter((e) => e.from === lock.id).map((e) => e.to)).toEqual([compose.id]);
    expect(graph.edges.map((e) => edgeType(graph, e))).not.toContain(null);
    expect(p.message).toBe("I propose a starting flow of 7 nodes: copy, key visual, the original logo composed on it, a brand check and a social output.");
  });

  it("answers any message on an empty canvas with the starter, and in the person's language", () => {
    const [p, ...rest] = propose("xin chào", ctxOf(emptyGraph(), [LOCK, BAN], "vi"));
    expect(rest).toEqual([]);
    expect(p!.message).toMatch(/^Mình đề xuất flow khởi đầu gồm 7 node/);
    expect(p!.ops.add.nodes[0]!.title).toBe("Nội dung chính");
  });

  it("adds Producer's reel from the key visual, never from the composed still, with voice, music, cut, check and output", () => {
    const g = accept(emptyGraph(), starterFlow(ctxOf(emptyGraph())).ops);
    const props = propose("add a video reel with voice and music", ctxOf(g));
    const reel = props.find((p) => p.agent === "producer")!;
    expect(reel.ops.add.nodes.map((n) => n.kind)).toEqual(["video", "voice", "music", "compose", "check", "output"]);
    const { graph, dropped } = applyOps(g, reel.ops);
    expect(dropped).toEqual([]);
    const video = reel.ops.add.nodes[0]!;
    const kv = g.nodes.find((n) => n.kind === "image")!;
    const intoVideo = graph.edges.filter((e) => e.to === video.id).map((e) => graph.nodes.find((n) => n.id === e.from)!.kind);
    expect(intoVideo.sort()).toEqual(["image", "text"]);
    expect(graph.edges.some((e) => e.from === kv.id && e.to === video.id)).toBe(true);
    const out = reel.ops.add.nodes.find((n) => n.kind === "output")!;
    expect(out.config.format).toBe("cut");
    const cut = reel.ops.add.nodes.find((n) => n.kind === "compose")!;
    expect(cut.config.mode).toBe("cut");
    expect(graph.edges.some((e) => e.to === cut.id && graph.nodes.find((n) => n.id === e.from)?.kind === "lock")).toBe(true);
  });

  it("has Brand Guardian put a check before an output that has none, by replacing the edge", () => {
    const g = accept(emptyGraph(), starterFlow(ctxOf(emptyGraph())).ops);
    const check = g.nodes.find((n) => n.kind === "check")!;
    const out = g.nodes.find((n) => n.kind === "output")!;
    const compose = g.nodes.find((n) => n.kind === "compose")!;
    const bare: FlowGraph = { nodes: g.nodes.filter((n) => n.id !== check.id), edges: [...g.edges.filter((e) => e.from !== check.id && e.to !== check.id), { id: `${compose.id}:${out.id}`, from: compose.id, to: out.id }] };
    const audit = auditFlow(ctxOf(bare))!;
    expect(audit.agent).toBe("brand");
    expect(audit.ops.remove).toEqual([`${compose.id}:${out.id}`]);
    expect(audit.message).toContain(`${out.title} has no check before it`);
    const fixed = applyOps(bare, audit.ops).graph;
    const added = audit.ops.add.nodes.find((n) => n.kind === "check")!;
    expect(fixed.edges.find((e) => e.to === out.id)!.from).toBe(added.id);
    expect(auditFlow(ctxOf(fixed))).toBeNull();
  });

  it("has Brand Guardian join a missing lock to compose and a missing blocking rule to a narrowed check", () => {
    const g = accept(emptyGraph(), starterFlow(ctxOf(emptyGraph(), [])).ops);
    const check = g.nodes.find((n) => n.kind === "check")!;
    const tone = { ...g, nodes: [...g.nodes, { id: "tone", kind: "rule" as const, title: "Plain words", x: 0, y: 600, config: { ruleId: TONE.id } }] };
    const narrowed = accept(tone, { add: { nodes: [], edges: [{ id: `tone:${check.id}`, from: "tone", to: check.id }] }, remove: [], edit: [] });
    const audit = auditFlow(ctxOf(narrowed))!;
    expect(audit.ops.add.nodes.map((n) => [n.kind, n.config.ruleId])).toEqual([
      ["lock", LOCK.id],
      ["rule", BAN.id],
    ]);
    const fixed = applyOps(narrowed, audit.ops).graph;
    const lock = fixed.nodes.find((n) => n.kind === "lock")!;
    expect(fixed.edges.find((e) => e.from === lock.id)!.to).toBe(fixed.nodes.find((n) => n.kind === "compose")!.id);
    const ban = fixed.nodes.find((n) => n.config.ruleId === BAN.id)!;
    expect(fixed.edges.find((e) => e.from === ban.id)!.to).toBe(check.id);
  });

  it("adds one node on /node, and switches the model nodes on a model's name", () => {
    const g = accept(emptyGraph(), starterFlow(ctxOf(emptyGraph())).ops);
    const [one] = propose("/node music", ctxOf(g));
    expect(one).toMatchObject({ agent: "producer", message: "One Music node added." });
    expect(one!.ops.add.nodes).toEqual([expect.objectContaining({ kind: "music", title: "Music" })]);

    const pick = modelChoices("image").find((c) => c.model === "gpt-image-2")!;
    const props = propose(`use ${pick.model}`, ctxOf(g));
    const switched = props.find((p) => p.ops.edit.length)!;
    expect(switched.agent).toBe("visual");
    const kv = g.nodes.find((n) => n.kind === "image")!;
    expect(switched.ops.edit).toEqual([{ id: kv.id, config: { ...kv.config, target: { connector: pick.connector, model: pick.model } } }]);
    expect(applyOps(g, switched.ops).graph.nodes.find((n) => n.id === kv.id)!.config.target).toEqual({ connector: pick.connector, model: pick.model });
  });

  it("refuses a stale proposal whose node is already on the canvas", () => {
    const p = starterFlow(ctxOf(emptyGraph()));
    const g = applyOps(emptyGraph(), p.ops).graph;
    expect(() => applyOps(g, p.ops)).toThrow(FlowError);
  });
});
