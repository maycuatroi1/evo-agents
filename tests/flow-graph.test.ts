import { describe, expect, it } from "vitest";
import {
  FlowError,
  FlowGraph,
  addEdge,
  edgeProblem,
  edgeType,
  flowEstimate,
  modelChoices,
  newNode,
  nodeEstimate,
  nodeHashes,
  readGraph,
  removeNode,
  runOrder,
  staleNodes,
  targetOf,
  validGraph,
  type FlowNode,
  type NodeKind,
} from "@/lib/flow/graph";

// The Flow's graph: typed edges, a lock that never reaches a model, no loops, the dependency order a run takes, the
// hashes that tell what a change made stale, and the cost a run is expected to have.

const at = (x: number, y = 0) => ({ x, y });
const node = (kind: NodeKind, id: string, x = 0, config: Partial<FlowNode["config"]> = {}): FlowNode => {
  const n = newNode(kind, id, at(x), id);
  return { ...n, config: { ...n.config, ...config } };
};

function graphOf(nodes: FlowNode[], edges: [string, string][] = []): FlowGraph {
  let g: FlowGraph = { nodes, edges: [] };
  for (const [a, b] of edges) g = addEdge(g, a, b);
  return g;
}

const starter = () =>
  graphOf(
    [
      node("text", "copy", 0, { text: "Open a Lumen account in minutes." }),
      node("image", "kv", 260, { text: "a lantern festival key visual" }),
      node("lock", "logo", 0, { ruleId: "6f1c2a7e-0b0c-4c8e-9d61-2f3b4c5d6e7f" }),
      node("compose", "compose", 520),
      node("check", "check", 780),
      node("output", "social", 1040, { format: "social" }),
    ],
    [
      ["copy", "kv"],
      ["kv", "compose"],
      ["logo", "compose"],
      ["copy", "compose"],
      ["compose", "check"],
      ["check", "social"],
    ],
  );

describe("flow graph edges", () => {
  it("types an edge by what its source puts out, and a check passes on what it checked", () => {
    const g = starter();
    const type = (id: string) => edgeType(g, g.edges.find((e) => e.id === id)!);
    expect(type("copy:kv")).toBe("text");
    expect(type("kv:compose")).toBe("image");
    expect(type("logo:compose")).toBe("lock");
    expect(type("check:social")).toBe("image");
  });

  it("never joins a brand lock to a model node", () => {
    const g = starter();
    for (const kind of ["image", "video", "voice", "music"] as const) {
      const withModel = { ...g, nodes: [...g.nodes, node(kind, `m-${kind}`, 300)] };
      expect(edgeProblem(withModel, "logo", `m-${kind}`)).toMatch(/never goes to a model/);
    }
    expect(() => addEdge({ ...g, nodes: [...g.nodes, node("image", "kv2", 300)] }, "logo", "kv2")).toThrow(FlowError);
  });

  it("refuses an edge a node does not take, a second input past its limit, a self edge and a loop", () => {
    const g = starter();
    expect(edgeProblem(g, "copy", "copy")).toMatch(/does not feed itself/);
    expect(edgeProblem(g, "copy", "social")).toMatch(/does not take text/);
    expect(edgeProblem({ ...g, nodes: [...g.nodes, node("image", "kv2", 300)] }, "kv2", "compose")).toMatch(/at most 1 image/);
    const chain = graphOf([node("image", "a"), node("check", "b", 260), node("check", "c", 520)], [["a", "b"], ["b", "c"]]);
    expect(edgeProblem(chain, "c", "b")).toMatch(/already joined|loop|at most/);
    const two = graphOf([node("image", "a"), node("check", "b", 260), node("check", "c", 520)], [["a", "b"]]);
    expect(edgeProblem(addEdge(two, "b", "c"), "c", "b")).not.toBeNull();
  });

  it("drops the edges a change made invalid when the graph is saved, and names them", () => {
    const g = starter();
    const asCut = { ...g, nodes: g.nodes.map((n) => (n.id === "compose" ? { ...n, config: { ...n.config, mode: "cut" as const } } : n)) };
    const { graph, dropped } = validGraph(asCut);
    // A cut puts out video: the social output takes an image, so the check's edge to it no longer holds.
    expect(dropped.map((e) => e.id)).toEqual(["check:social"]);
    expect(graph.edges).toHaveLength(g.edges.length - 1);
    expect(removeNode(g, "compose").edges.map((e) => e.id)).toEqual(["copy:kv", "check:social"]);
  });

  it("reads anything that does not parse as an empty graph", () => {
    expect(readGraph({ nodes: [{ id: "bad id with spaces", kind: "text" }] })).toEqual({ nodes: [], edges: [] });
    expect(FlowGraph.safeParse(starter()).success).toBe(true);
  });
});

describe("flow graph order and staleness", () => {
  it("runs every node after the ones it reads, ties left to right", () => {
    const order = runOrder(starter()).map((n) => n.id);
    expect(order.indexOf("copy")).toBeLessThan(order.indexOf("kv"));
    expect(order.indexOf("logo")).toBeLessThan(order.indexOf("compose"));
    expect(order.indexOf("kv")).toBeLessThan(order.indexOf("compose"));
    expect(order.slice(-3)).toEqual(["compose", "check", "social"]);
    expect(order.slice(0, 2)).toEqual(["copy", "logo"]);
  });

  it("makes stale what a change reaches downstream, and nothing upstream or aside", () => {
    const g = starter();
    const last = nodeHashes(g);
    expect(staleNodes(g, last).size).toBe(0);
    const edited = { ...g, nodes: g.nodes.map((n) => (n.id === "kv" ? { ...n, config: { ...n.config, text: "a river market at dusk" } } : n)) };
    expect([...staleNodes(edited, last)].sort()).toEqual(["check", "compose", "kv", "social"]);
    // A move on the canvas changes nothing a run reads.
    const moved = { ...g, nodes: g.nodes.map((n) => (n.id === "kv" ? { ...n, x: 900, y: 400 } : n)) };
    expect(staleNodes(moved, last).size).toBe(0);
    // What a node reads from outside the graph (its rules) counts too.
    expect([...staleNodes(g, last, (n) => (n.kind === "check" ? "rules v2" : null))].sort()).toEqual(["check", "social"]);
  });
});

describe("flow graph models and cost", () => {
  it("offers the adapter models that serve each slot, and the person's choice wins over the route", () => {
    const images = modelChoices("image");
    expect(images.length).toBeGreaterThan(0);
    const pick = images[images.length - 1]!;
    const kv = node("image", "kv", 0, { target: { connector: pick.connector, model: pick.model } });
    expect(targetOf(kv)).toEqual({ connector: pick.connector, model: pick.model });
    expect(targetOf(node("text", "copy"))).toBeNull();
  });

  it("estimates a model node from its model's price, nothing for the others, and sums the flow", () => {
    const g = starter();
    const kv = g.nodes.find((n) => n.id === "kv")!;
    const each = nodeEstimate(kv);
    expect(each).toBeGreaterThan(0);
    for (const n of g.nodes.filter((x) => x.id !== "kv")) expect(nodeEstimate(n)).toBe(0);
    expect(flowEstimate(g)).toBe(each);
    expect(flowEstimate(g, undefined, new Set(["compose"]))).toBe(0);
    const video = node("video", "v", 0, { durationS: 4 });
    const longer = node("video", "v", 0, { durationS: 8 });
    expect(nodeEstimate(longer)).toBeGreaterThanOrEqual(nodeEstimate(video));
  });
});
