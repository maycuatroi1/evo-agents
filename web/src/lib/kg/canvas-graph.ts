import Graph from "graphology";
import forceAtlas2 from "graphology-layout-forceatlas2";

import type { Theme } from "./canvas-theme";

export type CanvasLayout = "force" | "radial" | "tree";

export type CanvasNode = {
  label: string;
  kind: string;
  x: number;
  y: number;
  size: number;
  color: string;
  ringColor: string;
  ring: number;
  weight: number;
  anchor?: string;
  badge?: string;
  hidden?: boolean;
};

export type CanvasEdge = {
  label: string;
  size: number;
  color: string;
  type: "line" | "arrow";
  weak?: boolean;
  quiet?: boolean;
  hidden?: boolean;
};

export type CanvasGraph = Graph<CanvasNode, CanvasEdge>;

export function canvasGraph(): CanvasGraph {
  return new Graph<CanvasNode, CanvasEdge>({ type: "mixed", multi: true });
}

export const RING = { strong: 0.3, soft: 0.22, hollow: 0.34 } as const;

function parseHex(colour: string): [number, number, number] | null {
  const hex = colour.trim().replace(/^#/, "");
  const full = hex.length === 3 ? [...hex].map((c) => c + c).join("") : hex.slice(0, 6);
  if (!/^[0-9a-f]{6}$/i.test(full)) return null;
  return [0, 2, 4].map((at) => Number.parseInt(full.slice(at, at + 2), 16)) as [number, number, number];
}

export function mix(colour: string, towards: string, amount: number): string {
  const a = parseHex(colour);
  const b = parseHex(towards);
  if (!a || !b) return colour;
  const t = Math.min(1, Math.max(0, amount));
  return `#${a.map((value, i) => Math.round(value + (b[i]! - value) * t).toString(16).padStart(2, "0")).join("")}`;
}

export function restEdgeColour(theme: Pick<Theme, "subtle" | "surface">): string {
  return mix(theme.subtle, theme.surface, 0.55);
}

export function seedPosition(id: string): { x: number; y: number } {
  let a = 2166136261;
  let b = 5381;
  for (const char of id) {
    a = Math.imul(a ^ char.charCodeAt(0), 16777619) >>> 0;
    b = ((b << 5) + b + char.charCodeAt(0)) >>> 0;
  }
  return { x: (a / 0xffffffff) * 2 - 1, y: (b / 0xffffffff) * 2 - 1 };
}

export type Place = { x: number; y: number };

function spanOf(places: ReadonlyMap<string, Place>): { span: number; centre: Place } {
  if (places.size === 0) return { span: 100, centre: { x: 0, y: 0 } };
  let [minX, minY, maxX, maxY] = [Infinity, Infinity, -Infinity, -Infinity];
  for (const { x, y } of places.values()) {
    minX = Math.min(minX, x);
    minY = Math.min(minY, y);
    maxX = Math.max(maxX, x);
    maxY = Math.max(maxY, y);
  }
  return { span: Math.max(maxX - minX, maxY - minY, 100), centre: { x: (minX + maxX) / 2, y: (minY + maxY) / 2 } };
}

export function placeNodes(graph: Graph<CanvasNode, CanvasEdge>, previous: ReadonlyMap<string, Place>): string[] {
  const { span, centre } = spanOf(previous);
  const near = span * 0.04;
  const fresh: string[] = [];
  graph.forEachNode((node) => {
    const known = previous.get(node);
    if (known) graph.mergeNodeAttributes(node, { x: known.x, y: known.y });
    else fresh.push(node);
  });
  for (const node of fresh) {
    const { anchor } = graph.getNodeAttributes(node);
    const from = anchor && previous.has(anchor) ? anchor : graph.neighbors(node).find((other) => previous.has(other));
    const seed = seedPosition(node);
    const at = from ? previous.get(from)! : null;
    graph.mergeNodeAttributes(
      node,
      at ? { x: at.x + seed.x * near, y: at.y + seed.y * near } : { x: centre.x + (seed.x * span) / 2, y: centre.y + (seed.y * span) / 2 },
    );
  }
  return fresh;
}

const GAP = 22;

const byWeight = (graph: Graph<CanvasNode, CanvasEdge>) => (a: string, b: string) =>
  graph.getNodeAttribute(b, "weight") - graph.getNodeAttribute(a, "weight") || (a < b ? -1 : a > b ? 1 : 0);

function stepsFrom(graph: Graph<CanvasNode, CanvasEdge>, root: string): Map<string, number> {
  const out = new Map([[root, 0]]);
  const queue = [root];
  for (let at = 0; at < queue.length; at += 1) {
    const node = queue[at]!;
    const next = graph.neighbors(node).filter((other) => !out.has(other)).sort(byWeight(graph));
    for (const other of next) {
      out.set(other, out.get(node)! + 1);
      queue.push(other);
    }
  }
  return out;
}

export function radialLevels(graph: Graph<CanvasNode, CanvasEdge>, root: string | null): Map<string, number> {
  const out = new Map<string, number>();
  if (root && graph.hasNode(root)) {
    const steps = stepsFrom(graph, root);
    const beyond = Math.max(0, ...steps.values()) + 1;
    graph.forEachNode((node) => out.set(node, steps.get(node) ?? beyond));
    return out;
  }
  const heaviest = Math.max(1, ...graph.mapNodes((_, attributes) => attributes.weight));
  graph.forEachNode((node, attributes) => out.set(node, Math.min(3, Math.floor(((heaviest - attributes.weight) / heaviest) * 4))));
  return out;
}

export function radialPositions(graph: Graph<CanvasNode, CanvasEdge>, root: string | null): Map<string, Place> {
  const levels = radialLevels(graph, root);
  const rings = new Map<number, string[]>();
  for (const [node, level] of levels) rings.set(level, [...(rings.get(level) ?? []), node]);
  const size = (node: string) => graph.getNodeAttribute(node, "size");
  const out = new Map<string, Place>();
  let radius = 0;
  let inner = 0;
  for (const level of [...rings.keys()].sort((a, b) => a - b)) {
    const nodes = rings.get(level)!.sort(byWeight(graph));
    const widest = Math.max(...nodes.map(size));
    if (out.size === 0 && nodes.length === 1) {
      out.set(nodes[0]!, { x: 0, y: 0 });
      inner = widest;
      continue;
    }
    const around = nodes.reduce((sum, node) => sum + 2 * size(node) + GAP, 0);
    radius = Math.max(radius + inner + widest + 2 * GAP, around / (2 * Math.PI));
    let angle = -Math.PI / 2;
    for (const node of nodes) {
      const share = ((2 * size(node) + GAP) / around) * 2 * Math.PI;
      out.set(node, { x: radius * Math.cos(angle + share / 2), y: radius * Math.sin(angle + share / 2) });
      angle += share;
    }
    inner = widest;
  }
  return out;
}

export function treePositions(graph: Graph<CanvasNode, CanvasEdge>, root: string | null): Map<string, Place> {
  const out = new Map<string, Place>();
  if (graph.order === 0) return out;
  const start = root && graph.hasNode(root) ? root : graph.nodes().sort(byWeight(graph))[0]!;
  const steps = stepsFrom(graph, start);
  const beyond = Math.max(0, ...steps.values()) + 1;
  const rows = new Map<number, string[]>();
  // The search's order of visit keeps the children of one parent together in their row.
  const visited = [...steps.keys(), ...graph.nodes().filter((node) => !steps.has(node))];
  for (const node of visited) {
    const row = steps.get(node) ?? beyond;
    rows.set(row, [...(rows.get(row) ?? []), node]);
  }
  const size = (node: string) => graph.getNodeAttribute(node, "size");
  const tallest = Math.max(...graph.mapNodes((node) => size(node)));
  const rowGap = 2 * tallest + 4 * GAP;
  for (const [row, nodes] of rows) {
    const width = nodes.reduce((sum, node) => sum + 2 * size(node) + GAP, 0);
    let x = -width / 2;
    for (const node of nodes) {
      out.set(node, { x: x + size(node) + GAP / 2, y: -row * rowGap });
      x += 2 * size(node) + GAP;
    }
  }
  return out;
}

export function forceIterations(order: number, settled: boolean): number {
  if (settled) return 40;
  return order > 600 ? 120 : order > 200 ? 200 : 300;
}

export function forcePositions(graph: Graph<CanvasNode, CanvasEdge>, settled: boolean): Map<string, Place> {
  if (graph.order < 2) return new Map(graph.mapNodes((node) => [node, { x: 0, y: 0 }] as const));
  const positions = forceAtlas2(graph, {
    iterations: forceIterations(graph.order, settled),
    settings: { ...forceAtlas2.inferSettings(graph), adjustSizes: true, barnesHutOptimize: graph.order > 300 },
    getEdgeWeight: "size",
  });
  return new Map(Object.entries(positions));
}

export function layoutPositions(
  graph: Graph<CanvasNode, CanvasEdge>,
  layout: CanvasLayout,
  { root, settled }: { root: string | null; settled: boolean },
): Map<string, Place> {
  if (layout === "radial") return radialPositions(graph, root);
  if (layout === "tree") return treePositions(graph, root);
  return forcePositions(graph, settled);
}
