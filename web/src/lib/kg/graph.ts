import type { GraphEdge, GraphNode, Neighbourhood, NeighbourGroup, Relation } from "./types";

export type Tone = 1 | 2 | 3 | 4 | 5;

const KIND_TONES: Record<string, Tone> = {
  Document: 1,
  Section: 1,
  File: 3,
  Directory: 3,
  Repo: 3,
  Symbol: 3,
  Commit: 3,
  Plan: 4,
  PlanStep: 4,
  Seam: 4,
  Requirement: 2,
  UseCase: 2,
  Ticket: 2,
  Claim: 2,
  Source: 5,
  Person: 5,
  SignalKey: 5,
};
const OTHER_TONE: Tone = 5;

export function kindTone(kind: string): Tone {
  return KIND_TONES[kind] ?? OTHER_TONE;
}

export function displayName(node: { id: string; name?: string | null }): string {
  return node.name && node.name.trim() ? node.name : node.id;
}

export function shortLabel(text: string, max = 28): string {
  return text.length <= max ? text : `${text.slice(0, max - 1)}…`;
}

const GENERIC_FILES = new Set(["page.tsx", "layout.tsx", "loading.tsx", "route.ts", "index.ts", "index.tsx", "__init__.py", "README.md"]);

export function nodeLabel(name: string): string {
  const parts = name.split("/").filter(Boolean);
  if (parts.length < 2) return shortLabel(name);
  const last = parts[parts.length - 1]!;
  return shortLabel(GENERIC_FILES.has(last) ? `${parts[parts.length - 2]}/${last}` : last);
}

const collator = new Intl.Collator("vi", { sensitivity: "base", numeric: true });

export function orderNodes(nodes: readonly GraphNode[]): GraphNode[] {
  return [...nodes].sort(
    (a, b) =>
      a.hop - b.hop ||
      collator.compare(a.kind, b.kind) ||
      collator.compare(displayName(a), displayName(b)) ||
      collator.compare(a.id, b.id),
  );
}

export type Direction = "out" | "in";

export type NeighbourRow = {
  edge: GraphEdge;
  direction: Direction;
  node: GraphNode;
};

export function neighboursOf(view: Pick<Neighbourhood, "nodes" | "edges">, id: string): NeighbourRow[] {
  const byId = new Map(view.nodes.map((node) => [node.id, node]));
  const rows: NeighbourRow[] = [];
  for (const edge of view.edges) {
    if (edge.src !== id && edge.dst !== id) continue;
    const direction: Direction = edge.src === id ? "out" : "in";
    const other = byId.get(direction === "out" ? edge.dst : edge.src);
    if (other) rows.push({ edge, direction, node: other });
  }
  return rows.sort(
    (a, b) =>
      collator.compare(a.edge.rel, b.edge.rel) ||
      (a.direction === b.direction ? 0 : a.direction === "out" ? -1 : 1) ||
      collator.compare(displayName(a.node), displayName(b.node)) ||
      collator.compare(a.node.id, b.node.id),
  );
}

export type RowGroup = Pick<NeighbourGroup, "key" | "rel" | "direction" | "kind" | "total"> & {
  rows: NeighbourRow[];
  hidden: number;
};

export function groupKey(direction: Direction, rel: string, kind: string): string {
  return `${direction}:${rel}:${kind}`;
}

export function neighbourGroups(view: Pick<Neighbourhood, "focus" | "nodes" | "edges" | "groups">, id: string): RowGroup[] {
  const rows = neighboursOf(view, id);
  const byKey = new Map<string, NeighbourRow[]>();
  for (const row of rows) {
    const key = groupKey(row.direction, row.edge.rel, row.node.kind);
    byKey.set(key, [...(byKey.get(key) ?? []), row]);
  }
  if (id === view.focus && view.groups.length > 0) {
    return view.groups.map((group) => {
      const found = byKey.get(group.key) ?? [];
      const place = new Map(group.shown.map((node, index) => [node, index]));
      const listed = found
        .filter((row) => place.has(row.node.id))
        .sort((a, b) => (place.get(a.node.id) ?? 0) - (place.get(b.node.id) ?? 0));
      return { ...group, rows: listed, hidden: Math.max(0, group.total - group.shown.length) };
    });
  }
  return [...byKey.entries()]
    .map(([key, listed]) => {
      const [first] = listed;
      return {
        key,
        rel: first.edge.rel,
        direction: first.direction,
        kind: first.node.kind,
        total: new Set(listed.map((row) => row.node.id)).size,
        rows: listed,
        hidden: 0,
      };
    })
    .sort(
      (a, b) =>
        collator.compare(a.rel, b.rel) ||
        (a.direction === b.direction ? 0 : a.direction === "out" ? -1 : 1) ||
        collator.compare(a.kind, b.kind),
    );
}

export function step(ordered: readonly GraphNode[], current: string, delta: 1 | -1): string {
  if (ordered.length === 0) return current;
  const index = ordered.findIndex((node) => node.id === current);
  const next = index < 0 ? 0 : (index + delta + ordered.length) % ordered.length;
  return ordered[next].id;
}

export type RelationGroup = { key: string; rel: string; direction: Direction; relations: Relation[] };

export function groupRelations(outgoing: readonly Relation[], incoming: readonly Relation[]): RelationGroup[] {
  const groups = new Map<string, RelationGroup>();
  const add = (relation: Relation, direction: Direction) => {
    const key = `${relation.rel}:${direction}`;
    const group = groups.get(key) ?? { key, rel: relation.rel, direction, relations: [] };
    group.relations.push(relation);
    groups.set(key, group);
  };
  for (const relation of outgoing) add(relation, "out");
  for (const relation of incoming) add(relation, "in");
  return [...groups.values()].sort(
    (a, b) =>
      collator.compare(a.rel, b.rel) || (a.direction === b.direction ? 0 : a.direction === "out" ? -1 : 1),
  );
}

export function kindsOf(nodes: readonly GraphNode[]): string[] {
  return [...new Set(nodes.map((node) => node.kind))].sort((a, b) => collator.compare(a, b));
}
