import dagre from "@dagrejs/dagre";

import type { EdgeKind, NodeKind, Position, Spec, SpecNode } from "./systems";

export const SLOT_WIDTH = 220;
export const SLOT_HEIGHT = 76;

export const NODE_SIZE: Record<NodeKind, { width: number; height: number }> = {
  entry: { width: 176, height: 48 },
  agent: { width: 76, height: 76 },
  orchestrator: { width: 76, height: 76 },
  kg: { width: 208, height: 56 },
  curator: { width: 52, height: 52 },
  service: { width: 208, height: 56 },
};

export const ROUND_KINDS: ReadonlySet<NodeKind> = new Set<NodeKind>(["agent", "orchestrator"]);

export function drawnAt(kind: NodeKind, slot: Position): Position {
  const size = NODE_SIZE[kind];
  return { x: slot.x + (SLOT_WIDTH - size.width) / 2, y: slot.y + (SLOT_HEIGHT - size.height) / 2 };
}

export function slotOf(kind: NodeKind, drawn: Position): Position {
  const size = NODE_SIZE[kind];
  return { x: drawn.x - (SLOT_WIDTH - size.width) / 2, y: drawn.y - (SLOT_HEIGHT - size.height) / 2 };
}

const FLOW_EDGES: ReadonlySet<EdgeKind> = new Set<EdgeKind>(["interacts", "feeds", "delivers"]);
const RANK_GAP = 110;
const ROW_GAP = 84;
const ABOVE = 170;
const BELOW = 190;
const BAND_STEP = SLOT_WIDTH + 40;

type Centre = { x: number; y: number };

function mean(values: readonly number[]): number | null {
  return values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null;
}

function spread(wishes: readonly { id: string; x: number }[]): Map<string, number> {
  const sorted = [...wishes].sort((a, b) => a.x - b.x);
  const xs: number[] = [];
  for (const [index, wish] of sorted.entries()) xs.push(index === 0 ? wish.x : Math.max(wish.x, xs[index - 1] + BAND_STEP));
  const shift = (mean(sorted.map((wish) => wish.x)) ?? 0) - (mean(xs) ?? 0);
  return new Map(sorted.map((wish, index) => [wish.id, xs[index] + shift]));
}

export function autoLayout(spec: Spec): Map<string, Position> {
  const flow = spec.nodes.filter((node) => node.kind === "entry" || node.kind === "agent" || node.kind === "service");
  const graph = new dagre.graphlib.Graph({ multigraph: true });
  graph.setGraph({ rankdir: "LR", nodesep: ROW_GAP, ranksep: RANK_GAP, marginx: 0, marginy: 0 });
  graph.setDefaultEdgeLabel(() => ({}));
  for (const node of flow) graph.setNode(node.id, { width: SLOT_WIDTH, height: SLOT_HEIGHT });
  spec.edges.forEach((edge, index) => {
    if (!FLOW_EDGES.has(edge.kind) || !graph.hasNode(edge.from) || !graph.hasNode(edge.to)) return;
    graph.setEdge(edge.from, edge.to, { weight: 2, minlen: 1 }, `e${index}`);
  });
  dagre.layout(graph);

  const centres = new Map<string, Centre>();
  for (const node of flow) {
    const box = graph.node(node.id);
    centres.set(node.id, { x: box?.x ?? 0, y: box?.y ?? 0 });
  }
  const flowXs = [...centres.values()].map((centre) => centre.x);
  const flowYs = [...centres.values()].map((centre) => centre.y);
  const top = flowYs.length ? Math.min(...flowYs) : 0;
  const bottom = flowYs.length ? Math.max(...flowYs) : 0;
  const middle = mean(flowXs) ?? 0;
  const start = flowXs.length ? Math.min(...flowXs) : 0;
  const end = flowXs.length ? Math.max(...flowXs) : 0;
  const xOf = (ids: readonly string[]) => mean(ids.flatMap((id) => (centres.has(id) ? [centres.get(id)!.x] : [])));

  const directedBy = (node: SpecNode) =>
    spec.edges.flatMap((edge) =>
      edge.kind === "orchestrates" && edge.from === node.id ? [edge.to] : edge.kind === "escalates" && edge.to === node.id ? [edge.from] : [],
    );
  const readersOf = (node: SpecNode) => spec.edges.flatMap((edge) => (edge.kind === "uses_kg" && edge.to === node.id ? [edge.from] : []));

  const above = spec.nodes
    .filter((node) => node.kind === "orchestrator" || node.kind === "curator")
    .map((node) => ({ id: node.id, x: node.kind === "curator" ? start - SLOT_WIDTH / 2 : (xOf(directedBy(node)) ?? middle) }));
  let after = end;
  const below = spec.nodes
    .filter((node) => node.kind === "kg")
    .map((node) => {
      const readers = readersOf(node);
      const x = xOf(readers);
      if (x !== null) return { id: node.id, x };
      after += BAND_STEP;
      return { id: node.id, x: after };
    });

  for (const [id, x] of spread(above)) centres.set(id, { x, y: top - ABOVE });
  for (const [id, x] of spread(below)) centres.set(id, { x, y: bottom + BELOW });

  const placed = new Map<string, Position>();
  for (const node of spec.nodes) {
    const centre = centres.get(node.id) ?? { x: 0, y: 0 };
    placed.set(node.id, { x: Math.round(centre.x - SLOT_WIDTH / 2), y: Math.round(centre.y - SLOT_HEIGHT / 2) });
  }
  return placed;
}

const WORDS_ABOVE = 40;
const WORDS_BELOW = 64;
const WORDS_BESIDE = 120;

export function boundsOf(spec: Spec): { x: number; y: number; width: number; height: number } {
  if (!spec.nodes.length) return { x: 0, y: 0, width: SLOT_WIDTH, height: SLOT_HEIGHT };
  const left = Math.min(...spec.nodes.map((node) => node.position.x));
  const top = Math.min(...spec.nodes.map((node) => node.position.y - WORDS_ABOVE));
  const right = Math.max(...spec.nodes.map((node) => node.position.x + SLOT_WIDTH + (node.kind === "curator" ? WORDS_BESIDE : 0)));
  const bottom = Math.max(...spec.nodes.map((node) => node.position.y + SLOT_HEIGHT + WORDS_BELOW));
  return { x: left, y: top, width: right - left, height: bottom - top };
}

export function laidOut(spec: Spec): Spec {
  const placed = autoLayout(spec);
  return { ...spec, nodes: spec.nodes.map((node) => ({ ...node, position: placed.get(node.id) ?? node.position })) };
}
