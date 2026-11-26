import { KINDS, type Kind } from "./kinds";
import type { GraphView, ViewEdge, ViewNode } from "./explore";

// Where each node of a neighbourhood sits on the canvas: the seeds at the centre, their neighbours on a first ring,
// the rest on a second, each ring ordered by kind so the same kinds sit together. Pure and deterministic: the same
// view lays out the same way, so a filter or a reload does not move what the reader was looking at.

export interface Placed {
  id: string;
  x: number;
  y: number;
  ring: number;
}

const RING = 260;

function byKind(a: ViewNode, b: ViewNode) {
  return KINDS.indexOf(a.kind) - KINDS.indexOf(b.kind) || a.id.localeCompare(b.id);
}

export function layout(view: Pick<GraphView, "nodes" | "edges" | "seeds">): Map<string, Placed> {
  const out = new Map<string, Placed>();
  const seeds = new Set(view.seeds);
  const near = new Set<string>();
  for (const e of view.edges) {
    if (seeds.has(e.src) && !seeds.has(e.dst)) near.add(e.dst);
    if (seeds.has(e.dst) && !seeds.has(e.src)) near.add(e.src);
  }
  const rings: ViewNode[][] = [[], [], []];
  for (const n of view.nodes) rings[seeds.has(n.id) ? 0 : near.has(n.id) ? 1 : 2]!.push(n);
  rings.forEach((ring, r) => {
    ring.sort(byKind);
    const radius = r === 0 ? (ring.length > 1 ? 90 : 0) : r * RING + Math.max(0, ring.length - 12) * 8;
    ring.forEach((n, i) => {
      const angle = (2 * Math.PI * i) / Math.max(1, ring.length) - Math.PI / 2 + r * 0.35;
      out.set(n.id, { id: n.id, x: Math.round(radius * Math.cos(angle)) + 0, y: Math.round(radius * Math.sin(angle)) + 0, ring: r });
    });
  });
  return out;
}

/** The nodes and edges a type filter keeps: an edge stays only when both its ends do. */
export function filterView<V extends Pick<GraphView, "nodes" | "edges">>(view: V, hidden: ReadonlySet<Kind>): { nodes: ViewNode[]; edges: ViewEdge[] } {
  const nodes = view.nodes.filter((n) => !hidden.has(n.kind));
  const kept = new Set(nodes.map((n) => n.id));
  return { nodes, edges: view.edges.filter((e) => kept.has(e.src) && kept.has(e.dst)) };
}

/** How many nodes of each kind a view holds, for the filter chips. */
export function kindCounts(view: Pick<GraphView, "nodes">): Map<Kind, number> {
  const counts = new Map<Kind, number>();
  for (const n of view.nodes) counts.set(n.kind, (counts.get(n.kind) ?? 0) + 1);
  return counts;
}
