import { describe, expect, it } from "vitest";
import { composeSvg, isDarkTone } from "@/lib/flow/compose";
import { addEdge, flowEstimate, newNode, nodeEstimate, type FlowGraph, type FlowNode, type NodeKind } from "@/lib/flow/graph";
import { runFlow, type FlowRunDeps, type WriteResult } from "@/lib/flow/run";
import { versionsOf } from "@/lib/flow/server";
import { logoPlacementOf, type BrandRule } from "@/lib/rules/model";

const LOGO = "6f1c2a7e-0b0c-4c8e-9d61-2f3b4c5d6e7f";
const WHITE = "7a1c2a7e-0b0c-4c8e-9d61-2f3b4c5d6e70";

const LOCK: BrandRule = {
  id: "11111111-1111-4111-8111-111111111111",
  kind: "lock",
  subtype: "logo",
  title: "Logo",
  text: "Use the master logo.",
  scope: ["all"],
  onViolation: "block",
  status: "active",
  checks: [{ kind: "logo_placement", label: "Logo zone", zone: "top-left", sizeShare: 0.12, marginShare: 0.04, whiteAssetId: WHITE }],
  assetIds: [LOGO],
};

const node = (kind: NodeKind, id: string, config: Partial<FlowNode["config"]> = {}): FlowNode => {
  const n = newNode(kind, id, { x: 0, y: 0 }, id);
  return { ...n, config: { ...n.config, ...config } };
};
const graphOf = (nodes: FlowNode[], edges: [string, string][]) => edges.reduce<FlowGraph>((g, [a, b]) => addEdge(g, a, b), { nodes, edges: [] });

function deps(write?: FlowRunDeps["write"]) {
  const composed: Parameters<FlowRunDeps["compose"]>[0][] = [];
  const d: FlowRunDeps = {
    call: async () => {
      throw new Error("no connector call expected");
    },
    rules: [LOCK],
    compose: async (v) => {
      composed.push(v);
      return { kind: "asset", assetId: "c0c0c0c0-0000-4000-8000-000000000001" };
    },
    output: async () => ({ versionId: "v1", version: 1 }),
    settled: async () => new Map(),
    write,
    campaignId: "c1",
    now: () => new Date("2026-12-09T09:00:00Z"),
  };
  return { d, composed };
}

describe("a10: the text node writes through the hub", () => {
  const g = graphOf([node("text", "t", { text: "Write a headline for the lantern festival", write: true }), node("check", "k")], [["t", "k"]]);

  it("asks the language slot and puts the answer on the edge", async () => {
    const asked: { slot: string; brief: string }[] = [];
    const { d } = deps(async (v) => {
      asked.push(v);
      return { status: "ok", text: "Light up the night", taskId: "task-9" } satisfies WriteResult;
    });
    const out = await runFlow(g, {}, d);
    expect(asked).toEqual([{ slot: "copywriter.copy", title: "t", brief: "Write a headline for the lantern festival" }]);
    expect(out.nodes.t).toMatchObject({ status: "done", text: "Light up the night", connector: "hub" });
    expect(out.nodes.k).toMatchObject({ status: "pass" });
    expect(out.estimateUsd).toBeGreaterThan(0);
  });

  it("blocks the flow when the DLP policy blocks the brief, and never ships the brief as copy", async () => {
    const { d } = deps(async () => ({ status: "blocked" }));
    const out = await runFlow(g, {}, d);
    expect(out.nodes.t).toMatchObject({ status: "blocked", message: "blocked by the DLP policy" });
    expect(out.nodes.t!.text).toBeUndefined();
    expect(out.nodes.k).toMatchObject({ status: "stopped" });
    expect(out.status).toBe("blocked");
  });

  it("fails when the model is unavailable instead of falling back to the brief", async () => {
    const { d } = deps(async () => ({ status: "unavailable", reason: "timeout" }));
    const out = await runFlow(g, {}, d);
    expect(out.nodes.t).toMatchObject({ status: "failed" });
    expect(out.nodes.t!.message).toContain("timeout");
  });

  it("keeps a text node without write as written, with no call and no cost", async () => {
    const plain = graphOf([node("text", "t", { text: "Approved copy" }), node("check", "k")], [["t", "k"]]);
    const { d } = deps(async () => {
      throw new Error("must not be asked");
    });
    const out = await runFlow(plain, {}, d);
    expect(out.nodes.t).toMatchObject({ status: "done", text: "Approved copy" });
    expect(nodeEstimate(plain.nodes[0]!)).toBe(0);
  });

  it("estimates a text node that writes, and the flow's estimate counts it", () => {
    const n = g.nodes[0]!;
    expect(nodeEstimate(n)).toBeGreaterThan(0);
    expect(flowEstimate(g)).toBe(nodeEstimate(n));
  });
});

describe("a10: compose follows the brand lock's logo placement", () => {
  const g = graphOf([node("lock", "l", { ruleId: LOCK.id }), node("compose", "c", { placement: "bottom-right", background: "dark" }), node("output", "o")], [["l", "c"], ["c", "o"]]);

  it("hands compose the lock's zone, size, margin and white logo, over the node's own placement", async () => {
    const { d, composed } = deps();
    await runFlow(g, {}, d);
    expect(composed[0]).toMatchObject({ logoAssetId: LOGO, whiteLogoAssetId: WHITE, placement: "top-left", logoSize: 0.12, logoMargin: 0.04, background: "dark" });
  });

  it("falls back to the node's placement and the default size when the lock lays nothing down", async () => {
    const { d, composed } = deps();
    d.rules = [{ ...LOCK, checks: [] }];
    await runFlow(g, {}, d);
    expect(composed[0]).toMatchObject({ placement: "bottom-right", logoSize: null, logoMargin: null, whiteLogoAssetId: null });
  });

  it("reads the placement from the lock's checks", () => {
    expect(logoPlacementOf(LOCK)).toMatchObject({ zone: "top-left", whiteAssetId: WHITE });
    expect(logoPlacementOf({ checks: [] })).toBeNull();
  });

  it("places the master by the lock's size and margin and embeds it byte for byte", () => {
    const bytes = new Uint8Array([1, 2, 3]);
    const svg = composeSvg({ aspect: "1:1", base: { tone: "#1E2A44", label: "x" }, logo: { bytes, contentType: "image/png" }, copy: [], placement: "top-left", logoSize: 0.12, logoMargin: 0.04 });
    expect(svg).toContain(`href="data:image/png;base64,${Buffer.from(bytes).toString("base64")}" x="43" y="43" width="130" height="130"`);
  });

  it("keeps the 20 percent size and 6 percent margin without a lock's numbers", () => {
    const svg = composeSvg({ aspect: "1:1", base: { tone: "#FFFFFF", label: "x" }, logo: { bytes: new Uint8Array([1]), contentType: "image/png" }, copy: [], placement: "top-left" });
    expect(svg).toContain('x="65" y="65" width="216" height="216"');
  });

  it("tells a dark tone from a light one", () => {
    expect(isDarkTone("#1E2A44")).toBe(true);
    expect(isDarkTone("#FFFFFF")).toBe(false);
    expect(isDarkTone("blue")).toBe(false);
  });

  it("never sends the logo to a model: a lock beside an image node leaves its file out of the call", async () => {
    const g2 = graphOf([node("lock", "l", { ruleId: LOCK.id }), node("image", "i", { text: "a lantern" })], []);
    const { d } = deps();
    const seen: { prompt: string; ids: string[] }[] = [];
    d.call = async (v) => {
      seen.push({ prompt: v.prompt, ids: v.inputAssetIds });
      return { status: "refused", callId: "x", message: "stub" } as never;
    };
    await runFlow(g2, {}, d);
    expect(seen).toHaveLength(1);
    expect(seen[0]!.ids).not.toContain(LOGO);
    expect(seen[0]!.prompt).not.toContain(LOGO);
  });
});

describe("a10: the versions screen lists what the outputs wrote", () => {
  it("lists the versions and cuts of output nodes, leaving out kept results", () => {
    const g = graphOf([node("output", "o", { format: "social" }), node("output", "cut", { format: "cut" })], []);
    const run = (id: string, nodes: Record<string, unknown>) => ({ id, createdAt: new Date("2026-12-09T09:00:00Z"), by: "mai", revision: 3, nodes });
    const rows = versionsOf(g, [run("r2", { o: { versionId: "v2", version: 2 }, cut: { cutId: "cut-1" } }), run("r1", { o: { versionId: "v1", version: 1, reused: true } })]);
    expect(rows.map((r) => [r.runId, r.nodeId, r.version, r.cutId])).toEqual([
      ["r2", "o", 2, null],
      ["r2", "cut", null, "cut-1"],
    ]);
  });
});
