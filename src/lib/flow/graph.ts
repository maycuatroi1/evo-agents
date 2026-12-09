import { z } from "zod";
import { ADAPTER_CONNECTORS, defaultRoute, estimateUsd, servesCapability, type RouteTarget } from "../connectors/registry";
import { FORMAT_KEYS } from "../create/flow";

// A campaign's Flow: a graph of typed nodes the person and the crew build on a canvas, run in dependency order. Data
// and pure functions only, so the server routes, the run engine and the browser agree on what connects to what, the
// order a run takes, what a change makes stale and what a run is expected to cost.

export const NODE_KINDS = ["text", "image", "video", "voice", "music", "lock", "rule", "check", "compose", "output"] as const;
export type NodeKind = (typeof NODE_KINDS)[number];

/** What travels on an edge. A lock carries the master file of a brand lock, never to a model. */
export const PORT_TYPES = ["text", "image", "video", "audio", "rule", "lock"] as const;
export type PortType = (typeof PORT_TYPES)[number];

/** The nodes that call a connector: each through governedCall on its route slot. */
export const MODEL_KINDS = ["image", "video", "voice", "music"] as const;
export type ModelKind = (typeof MODEL_KINDS)[number];
export const isModelKind = (k: NodeKind): k is ModelKind => (MODEL_KINDS as readonly string[]).includes(k);

export const SLOT_OF: Record<ModelKind, string> = {
  image: "visual.key_visual",
  video: "visual.video_shot",
  voice: "producer.voice_over",
  music: "producer.music",
};
const CAPABILITY_OF = { image: "image", video: "video", voice: "voice", music: "music" } as const;

/** The crew agent a model node's call is made for, as the Rail's colors and the thread name it. */
export const AGENT_OF: Record<NodeKind, "lead" | "visual" | "producer" | "brand" | "copy"> = {
  text: "copy",
  image: "visual",
  video: "producer",
  voice: "producer",
  music: "producer",
  lock: "brand",
  rule: "brand",
  check: "brand",
  compose: "visual",
  output: "lead",
};

export const ASPECTS = ["16:9", "4:5", "1:1", "9:16"] as const;
export const PLACEMENTS = ["top-left", "top-right", "bottom-left", "bottom-right"] as const;
export const OUTPUT_TARGETS = [...FORMAT_KEYS, "cut"] as const;
export type OutputTarget = (typeof OUTPUT_TARGETS)[number];

const Target = z.object({ connector: z.string().min(1).max(40), model: z.string().min(1).max(80) });

/** Every node's settings in one shape; each kind reads the fields it has. */
export const NodeConfig = z
  .object({
    /** text: the copy; model nodes: the brief the prompt starts from. */
    text: z.string().max(4000).optional(),
    /** A model node's model, by the person's choice: none is the route's own. */
    target: Target.nullable().optional(),
    aspect: z.enum(ASPECTS).optional(),
    durationS: z.number().int().min(1).max(60).optional(),
    voice: z.string().max(60).optional(),
    /** lock and rule: the brand rule of the space. */
    ruleId: z.string().uuid().optional(),
    /** compose: a still with the lock's logo and the copy, or a cut of the video, stills and audio. */
    mode: z.enum(["image", "cut"]).optional(),
    placement: z.enum(PLACEMENTS).optional(),
    /** text: the model writes the copy from this brief instead of the text going out as written. */
    write: z.boolean().optional(),
    /** compose: the tone under the logo; a dark one takes the lock's white logo when it has one. */
    background: z.enum(["auto", "light", "dark"]).optional(),
    /** output: a deliverable version of this format, or the campaign's video cut. */
    format: z.enum(OUTPUT_TARGETS).optional(),
  })
  .strict();
export type NodeConfig = z.infer<typeof NodeConfig>;

export const FlowNode = z.object({
  id: z.string().regex(/^[A-Za-z0-9_-]{1,40}$/),
  kind: z.enum(NODE_KINDS),
  title: z.string().max(120),
  x: z.number().finite().min(-20000).max(20000),
  y: z.number().finite().min(-20000).max(20000),
  config: NodeConfig.default({}),
});
export type FlowNode = z.infer<typeof FlowNode>;

export const FlowEdge = z.object({
  id: z.string().regex(/^[A-Za-z0-9_:-]{1,90}$/),
  from: z.string().min(1).max(40),
  to: z.string().min(1).max(40),
});
export type FlowEdge = z.infer<typeof FlowEdge>;

export const MAX_NODES = 60;
export const MAX_EDGES = 160;

export const FlowGraph = z.object({
  nodes: z.array(FlowNode).max(MAX_NODES),
  edges: z.array(FlowEdge).max(MAX_EDGES),
});
export type FlowGraph = z.infer<typeof FlowGraph>;

export const emptyGraph = (): FlowGraph => ({ nodes: [], edges: [] });

/** A graph read back from storage; anything that does not parse starts empty instead of breaking the screen. */
export function readGraph(raw: unknown): FlowGraph {
  const parsed = FlowGraph.safeParse(raw);
  return parsed.success ? parsed.data : emptyGraph();
}

export class FlowError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

// ---- ports --------------------------------------------------------------------------------------------------------

/** What a node puts on its outgoing edges: a check passes on what it checked, an output ends the flow. */
export function outputOf(node: FlowNode, g: FlowGraph): PortType | null {
  switch (node.kind) {
    case "text":
      return "text";
    case "image":
      return "image";
    case "video":
      return "video";
    case "voice":
    case "music":
      return "audio";
    case "lock":
      return "lock";
    case "rule":
      return "rule";
    case "compose":
      return node.config.mode === "cut" ? "video" : "image";
    case "output":
      return null;
    case "check": {
      const seen = new Set<string>();
      let cur: FlowNode | undefined = node;
      // A chain of checks passes on what the first one checked.
      while (cur && cur.kind === "check" && !seen.has(cur.id)) {
        seen.add(cur.id);
        const ins: FlowNode[] = g.edges.filter((e) => e.to === cur!.id).map((e) => g.nodes.find((n) => n.id === e.from)).filter((n): n is FlowNode => !!n && n.kind !== "rule" && n.kind !== "lock");
        // What it passes on is its media when it reads one, the copy otherwise.
        cur = ins.find((n) => n.kind !== "text") ?? ins[0];
        if (cur && cur.kind !== "check") return outputOf(cur, g);
      }
      return null;
    }
  }
}

/** What a node takes in, and how many edges of each type at most. A lock goes only where no model reads it. */
export function accepts(node: FlowNode): Partial<Record<PortType, number>> {
  switch (node.kind) {
    case "text":
    case "lock":
    case "rule":
      return {};
    case "image":
    case "video":
      return { text: 4, image: 4, rule: 8 };
    case "voice":
    case "music":
      return { text: 4, rule: 8 };
    case "check":
      return { text: 1, image: 1, video: 1, audio: 1, rule: 12, lock: 6 };
    case "compose":
      return node.config.mode === "cut" ? { video: 12, image: 12, audio: 2, lock: 1, text: 1 } : { image: 1, lock: 1, text: 2 };
    case "output":
      return node.config.format === "cut" ? { video: 1 } : node.config.format === "pr" ? { text: 1 } : { image: 1 };
  }
}

export const edgeId = (from: string, to: string) => `${from}:${to}`;

/** Why the edge cannot go on the graph, or null when it can. */
export function edgeProblem(g: FlowGraph, from: string, to: string): string | null {
  const a = g.nodes.find((n) => n.id === from);
  const b = g.nodes.find((n) => n.id === to);
  if (!a || !b) return "the edge joins a node that is not on the canvas";
  if (a.id === b.id) return "a node does not feed itself";
  if (g.edges.some((e) => e.from === from && e.to === to)) return "the nodes are already joined";
  const type = outputOf(a, g);
  if (!type) return `${a.kind} has no output to join`;
  if (type === "lock" && isModelKind(b.kind)) return "a brand lock never goes to a model: join it to a compose, a check or an output";
  // A composed still carries the lock's master as placed: a model would redraw it.
  if (isModelKind(b.kind) && (a.kind === "compose" || (a.kind === "check" && composedSubject(g, a)))) return "a composed still carries the brand lock: it goes to a check or an output, never to a model";
  const max = accepts(b)[type] ?? 0;
  if (!max) return `${b.kind} does not take ${type}`;
  const taken = g.edges.filter((e) => e.to === to && edgeType(g, e) === type).length;
  if (taken >= max) return `${b.kind} takes at most ${max} ${type} input${max > 1 ? "s" : ""}`;
  if (reaches(g, to, from)) return "the edge would make a loop";
  return null;
}

/** Whether a check passes on a compose's output, through any chain of checks. */
function composedSubject(g: FlowGraph, check: FlowNode): boolean {
  const seen = new Set<string>();
  let cur: FlowNode | undefined = check;
  while (cur && cur.kind === "check" && !seen.has(cur.id)) {
    seen.add(cur.id);
    const id: string = cur.id;
    cur = g.edges.filter((e) => e.to === id).map((e) => g.nodes.find((n) => n.id === e.from)).find((n) => !!n && n.kind !== "rule" && n.kind !== "lock");
  }
  return cur?.kind === "compose";
}

/** Whether `to` is reached from `from` along the edges. */
function reaches(g: FlowGraph, from: string, to: string): boolean {
  const seen = new Set<string>();
  const stack = [from];
  while (stack.length) {
    const cur = stack.pop()!;
    if (cur === to) return true;
    if (seen.has(cur)) continue;
    seen.add(cur);
    for (const e of g.edges) if (e.from === cur) stack.push(e.to);
  }
  return false;
}

export function edgeType(g: FlowGraph, e: FlowEdge): PortType | null {
  const a = g.nodes.find((n) => n.id === e.from);
  return a ? outputOf(a, g) : null;
}

export function addEdge(g: FlowGraph, from: string, to: string): FlowGraph {
  const problem = edgeProblem(g, from, to);
  if (problem) throw new FlowError(422, problem);
  return { ...g, edges: [...g.edges, { id: edgeId(from, to), from, to }] };
}

/** The graph with the node's edges gone too. */
export function removeNode(g: FlowGraph, id: string): FlowGraph {
  return { nodes: g.nodes.filter((n) => n.id !== id), edges: g.edges.filter((e) => e.from !== id && e.to !== id) };
}

/** The graph as it may be saved: known nodes, edges that keep every rule, rebuilt one by one in their order. An edge
 * a change made invalid (a compose switched to cut, a node removed) is dropped and named. */
export function validGraph(raw: FlowGraph): { graph: FlowGraph; dropped: FlowEdge[] } {
  const ids = new Set<string>();
  const nodes = raw.nodes.filter((n) => (ids.has(n.id) ? false : (ids.add(n.id), true)));
  if (nodes.length > MAX_NODES) throw new FlowError(422, `a flow holds at most ${MAX_NODES} nodes`);
  let graph: FlowGraph = { nodes, edges: [] };
  const dropped: FlowEdge[] = [];
  for (const e of raw.edges) {
    if (edgeProblem(graph, e.from, e.to)) dropped.push(e);
    else graph = { ...graph, edges: [...graph.edges, { id: edgeId(e.from, e.to), from: e.from, to: e.to }] };
  }
  return { graph, dropped };
}

// ---- order --------------------------------------------------------------------------------------------------------

/** The nodes in dependency order: every node after the ones it reads. Ties keep the canvas order, left to right. */
export function runOrder(g: FlowGraph): FlowNode[] {
  const indeg = new Map(g.nodes.map((n) => [n.id, 0]));
  for (const e of g.edges) if (indeg.has(e.to) && indeg.has(e.from)) indeg.set(e.to, indeg.get(e.to)! + 1);
  const byPlace = (a: FlowNode, b: FlowNode) => a.x - b.x || a.y - b.y || a.id.localeCompare(b.id);
  const ready = g.nodes.filter((n) => indeg.get(n.id) === 0).sort(byPlace);
  const out: FlowNode[] = [];
  while (ready.length) {
    const n = ready.shift()!;
    out.push(n);
    for (const e of g.edges) {
      if (e.from !== n.id || !indeg.has(e.to)) continue;
      const left = indeg.get(e.to)! - 1;
      indeg.set(e.to, left);
      if (left === 0) {
        ready.push(g.nodes.find((x) => x.id === e.to)!);
        ready.sort(byPlace);
      }
    }
  }
  if (out.length !== g.nodes.length) throw new FlowError(422, "the flow has a loop");
  return out;
}

/** The nodes that feed `id`, in edge order. */
export function inputsOf(g: FlowGraph, id: string): FlowNode[] {
  return g.edges.filter((e) => e.to === id).flatMap((e) => g.nodes.filter((n) => n.id === e.from));
}

// ---- change -------------------------------------------------------------------------------------------------------

/** A short stable hash of a string (FNV-1a, 32 bits, hex): what a node's result is keyed on. */
export function fnv(s: string): string {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h.toString(16).padStart(8, "0");
}

const stable = (v: unknown): string =>
  v === null || typeof v !== "object"
    ? JSON.stringify(v ?? null)
    : Array.isArray(v)
      ? `[${v.map(stable).join(",")}]`
      : `{${Object.keys(v as object)
          .sort()
          .filter((k) => (v as Record<string, unknown>)[k] !== undefined)
          .map((k) => `${JSON.stringify(k)}:${stable((v as Record<string, unknown>)[k])}`)
          .join(",")}}`;

/** Each node's hash: its kind, its settings and the hashes of its inputs. A node whose hash did not change since its
 * last result keeps that result: a run makes again only what a change reaches. `extra` adds what a node reads from
 * outside the graph (a rule's text and checks). Position and title do not count. */
export function nodeHashes(g: FlowGraph, extra: (n: FlowNode) => unknown = () => null): Map<string, string> {
  const out = new Map<string, string>();
  for (const n of runOrder(g)) {
    const ins = g.edges.filter((e) => e.to === n.id).map((e) => out.get(e.from) ?? "");
    out.set(n.id, fnv(stable({ kind: n.kind, config: n.config, ins, extra: extra(n) })));
  }
  return out;
}

/** The nodes a run would make again, given the hashes of their last results. */
export function staleNodes(g: FlowGraph, last: ReadonlyMap<string, string>, extra?: (n: FlowNode) => unknown): Set<string> {
  const now = nodeHashes(g, extra);
  return new Set([...now].filter(([id, h]) => last.get(id) !== h).map(([id]) => id));
}

// ---- models and cost ----------------------------------------------------------------------------------------------

export interface ModelChoice extends RouteTarget {
  label: string;
  price: number;
  unit: string;
}

/** The models a model node can pick from: every adapter model that serves its slot. */
export function modelChoices(kind: ModelKind): ModelChoice[] {
  return ADAPTER_CONNECTORS.flatMap((c) =>
    c.models.filter((m) => servesCapability(c, m.id, CAPABILITY_OF[kind])).map((m) => ({ connector: c.id, model: m.id, label: `${c.name} ${m.label}`, price: m.price, unit: c.unit })),
  );
}

/** The model a node's call goes to first: the person's choice, else the route's primary. */
export function targetOf(node: FlowNode, route: (slot: string) => RouteTarget | null = (s) => defaultRoute(s).primary): RouteTarget | null {
  if (!isModelKind(node.kind)) return null;
  return node.config.target ?? route(SLOT_OF[node.kind]);
}

/** The route slot a text node that writes its copy asks, through the hub's model gateway. */
export const TEXT_SLOT = "copywriter.copy";

const LANGUAGE_USD_PER_1K_TOKENS = 0.002;
const WRITE_ANSWER_TOKENS = 400;
const CHARS_PER_TOKEN = 4;

/** What a language call is expected to cost: the prompt's tokens and a short answer at the list price per thousand. */
export function languageEstimateUsd(prompt: string): number {
  const tokens = Math.ceil(Array.from(prompt).length / CHARS_PER_TOKEN) + WRITE_ANSWER_TOKENS;
  return Math.round((tokens / 1000) * LANGUAGE_USD_PER_1K_TOKENS * 10_000) / 10_000;
}

/** What a node's call is expected to cost, in USD, before it runs: nothing for a node that calls no model. */
export function nodeEstimate(node: FlowNode, route?: (slot: string) => RouteTarget | null): number {
  if (node.kind === "text") return node.config.write ? languageEstimateUsd(node.config.text || node.title) : 0;
  const t = targetOf(node, route);
  if (!t) return 0;
  return estimateUsd(t, { prompt: node.config.text ?? node.title, durationS: node.kind === "video" || node.kind === "music" ? (node.config.durationS ?? 8) : undefined });
}

/** The flow's expected cost per run: what a run of every node would cost; `only` counts the nodes a run would make. */
export function flowEstimate(g: FlowGraph, route?: (slot: string) => RouteTarget | null, only?: ReadonlySet<string>): number {
  const sum = g.nodes.filter((n) => !only || only.has(n.id)).reduce((a, n) => a + nodeEstimate(n, route), 0);
  return Math.round(sum * 10_000) / 10_000;
}

/** A node's default settings and title, as the palette adds it. */
export function newNode(kind: NodeKind, id: string, at: { x: number; y: number }, title?: string): FlowNode {
  const config: NodeConfig =
    kind === "image"
      ? { text: "", aspect: "4:5" }
      : kind === "video"
        ? { text: "", aspect: "9:16", durationS: 6 }
        : kind === "voice"
          ? { text: "", voice: "Kore" }
          : kind === "music"
            ? { text: "", durationS: 15 }
            : kind === "compose"
              ? { mode: "image", placement: "bottom-right" }
              : kind === "output"
                ? { format: "social" }
                : kind === "text"
                  ? { text: "" }
                  : {};
  return { id, kind, title: title ?? kind, x: at.x, y: at.y, config };
}
