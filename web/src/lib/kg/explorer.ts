import { displayName, kindTone, nodeLabel, type Tone } from "./graph";
import { clusterColour, clusterIndex } from "./map";
import type { ClusterDetail, ClusterLink, ClusterSummary, MapNode } from "./types";

export type Scope = { kind: "overview" } | { kind: "cluster"; id: string } | { kind: "node"; id: string };

export const OVERVIEW: Scope = { kind: "overview" };

export function scopeKey(scope: Scope): string {
  return scope.kind === "overview" ? "overview" : `${scope.kind}:${scope.id}`;
}

type Params = { get(name: string): string | null };

export function parseScope(params: Params): Scope {
  const node = (params.get("node") ?? params.get("focus") ?? "").trim();
  if (node) return { kind: "node", id: node };
  const cluster = (params.get("cluster") ?? "").trim();
  if (cluster) return { kind: "cluster", id: cluster };
  return OVERVIEW;
}

export function withScope(params: Params & { toString(): string }, scope: Scope): URLSearchParams {
  const next = new URLSearchParams(params.toString());
  for (const name of ["node", "cluster", "focus"]) next.delete(name);
  if (scope.kind !== "overview") next.set(scope.kind, scope.id);
  return next;
}

export type Selection = { type: "cluster"; id: string } | { type: "node"; id: string } | null;

export type ExplorerElement = {
  group: "nodes" | "edges";
  data: Record<string, string | number | boolean | undefined>;
  classes?: string[];
};

export type NodeLook = { tone: Tone };

// -- Overview -----------------------------------------------------------------------------------------------------

export const STRONG_LINKS = 3;

export function clusterDiameter(size: number, largest: number): number {
  const min = 22;
  const max = 92;
  if (largest <= 0) return min;
  return Math.round(min + (max - min) * Math.sqrt(Math.max(size, 0) / largest));
}

export function linkWidth(weight: number, heaviest: number): number {
  if (heaviest <= 1) return 1;
  return Math.round((0.75 + 6.25 * (Math.log(Math.max(weight, 1)) / Math.log(heaviest))) * 100) / 100;
}

export function strongLinks(links: readonly ClusterLink[], per = STRONG_LINKS): Set<string> {
  const byCluster = new Map<string, ClusterLink[]>();
  for (const link of links) {
    for (const end of [link.a, link.b]) byCluster.set(end, [...(byCluster.get(end) ?? []), link]);
  }
  const kept = new Set<string>();
  for (const list of byCluster.values()) {
    for (const link of [...list].sort((x, y) => y.weight - x.weight).slice(0, per)) kept.add(linkKey(link));
  }
  return kept;
}

export function linkKey(link: Pick<ClusterLink, "a" | "b">): string {
  return `${link.a} ${link.b}`;
}

export function shownSize(cluster: Pick<ClusterSummary, "kinds">, hidden: ReadonlySet<string>): number {
  return Object.entries(cluster.kinds).reduce((sum, [kind, count]) => sum + (hidden.has(kind) ? 0 : count), 0);
}

export function overviewElements(
  clusters: readonly ClusterSummary[],
  links: readonly ClusterLink[],
  hidden: ReadonlySet<string> = new Set(),
): ExplorerElement[] {
  const index = clusterIndex(clusters);
  const largest = Math.max(0, ...clusters.map((cluster) => cluster.size));
  const heaviest = Math.max(0, ...links.map((link) => link.weight));
  const strong = strongLinks(links);
  const nodes: ExplorerElement[] = clusters.map((cluster) => {
    const shown = shownSize(cluster, hidden);
    return {
      group: "nodes",
      data: {
        id: cluster.id,
        label: cluster.label,
        size: cluster.size,
        diameter: clusterDiameter(cluster.size, largest),
        colour: clusterColour(index.get(cluster.id) ?? 0),
      },
      classes: ["cluster", ...(shown === 0 ? ["filtered"] : [])],
    };
  });
  const edges: ExplorerElement[] = links
    .filter((link) => index.has(link.a) && index.has(link.b))
    .map((link) => ({
      group: "edges",
      data: {
        id: `link:${linkKey(link)}`,
        source: link.a,
        target: link.b,
        weight: link.weight,
        width: linkWidth(link.weight, heaviest),
      },
      classes: ["link", ...(strong.has(linkKey(link)) ? [] : ["weak"])],
    }));
  return [...nodes, ...edges];
}

export function linkedClusters(
  id: string,
  clusters: readonly ClusterSummary[],
  links: readonly ClusterLink[],
): { cluster: ClusterSummary; weight: number }[] {
  const byId = new Map(clusters.map((cluster) => [cluster.id, cluster]));
  return links
    .filter((link) => link.a === id || link.b === id)
    .flatMap((link) => {
      const cluster = byId.get(link.a === id ? link.b : link.a);
      return cluster ? [{ cluster, weight: link.weight }] : [];
    })
    .sort((x, y) => y.weight - x.weight);
}

// -- Cluster ------------------------------------------------------------------------------------------------------

export const CLUSTER_DRAWN = 600;

export function nodeDiameter(degree: number, highest: number): number {
  const min = 12;
  const max = 30;
  if (highest <= 0) return min;
  return Math.round(min + (max - min) * Math.sqrt(Math.max(degree, 0) / highest));
}

export function memberDegrees(detail: Pick<ClusterDetail, "members" | "edges">): number[] {
  const degree = new Array<number>(detail.members.length).fill(0);
  for (const [a, b, weight] of detail.edges) {
    if (a === undefined || b === undefined) continue;
    degree[a] = (degree[a] ?? 0) + (weight ?? 1);
    degree[b] = (degree[b] ?? 0) + (weight ?? 1);
  }
  return degree;
}

export type ClusterDrawing = { elements: ExplorerElement[]; mode: "parts" | "members"; drawn: number; total: number };

export function clusterElements(detail: ClusterDetail, hidden: ReadonlySet<string> = new Set()): ClusterDrawing {
  return detail.subclusters.length > 0 ? partElements(detail, hidden) : memberElements(detail, hidden);
}

function memberNode(member: MapNode, degree: number, highest: number, hidden: ReadonlySet<string>): ExplorerElement {
  const tone = kindTone(member.kind);
  return {
    group: "nodes",
    data: {
      id: member.id,
      label: nodeLabel(displayName(member)),
      name: displayName(member),
      kind: member.kind,
      tone,
      degree,
      diameter: nodeDiameter(degree, highest),
    },
    classes: ["member", ...(hidden.has(member.kind) ? ["kind-hidden"] : [])],
  };
}

function memberElements(detail: ClusterDetail, hidden: ReadonlySet<string>): ClusterDrawing {
  const degree = memberDegrees(detail);
  const order = detail.members
    .map((member, index) => ({ member, index, degree: degree[index] ?? 0 }))
    .sort((a, b) => b.degree - a.degree || a.member.id.localeCompare(b.member.id));
  const drawn = order.slice(0, CLUSTER_DRAWN);
  const drawnIndex = new Set(drawn.map((entry) => entry.index));
  const highest = Math.max(0, ...drawn.map((entry) => entry.degree));
  const nodes = drawn.map(({ member, degree: d }) => memberNode(member, d, highest, hidden));
  const edges: ExplorerElement[] = detail.edges.flatMap(([a, b, weight], i) => {
    if (a === undefined || b === undefined || !drawnIndex.has(a) || !drawnIndex.has(b)) return [];
    const source = detail.members[a];
    const target = detail.members[b];
    if (!source || !target) return [];
    return [{ group: "edges", data: { id: `pair:${i}`, source: source.id, target: target.id, weight: weight ?? 1 }, classes: ["pair"] }];
  });
  return { elements: [...nodes, ...edges], mode: "members", drawn: drawn.length, total: detail.members.length };
}

function partElements(detail: ClusterDetail, hidden: ReadonlySet<string>): ClusterDrawing {
  const parts = detail.subclusters;
  const index = clusterIndex(parts);
  // A member outside every part stands for itself; the others count in their part.
  const endOf = (member: MapNode) => (member.sub && index.has(member.sub) ? member.sub : member.id);
  const loose = detail.members.filter((member) => !(member.sub && index.has(member.sub))).slice(0, CLUSTER_DRAWN);
  const looseIds = new Set(loose.map((member) => member.id));
  const weights = new Map<string, number>();
  for (const [a, b, weight] of detail.edges) {
    const x = a === undefined ? undefined : detail.members[a];
    const y = b === undefined ? undefined : detail.members[b];
    if (!x || !y) continue;
    const [p, q] = [endOf(x), endOf(y)].sort();
    if (p === q || !(index.has(p!) || looseIds.has(p!)) || !(index.has(q!) || looseIds.has(q!))) continue;
    weights.set(`${p} ${q}`, (weights.get(`${p} ${q}`) ?? 0) + (weight ?? 1));
  }
  const links = [...weights.entries()].map(([key, weight]) => {
    const [a, b] = key.split(" ") as [string, string];
    return { a, b, weight };
  });
  const largest = Math.max(0, ...parts.map((part) => part.size));
  const heaviest = Math.max(0, ...links.map((link) => link.weight));
  const strong = strongLinks(links);
  const partNodes: ExplorerElement[] = parts.map((part, i) => ({
    group: "nodes",
    data: {
      id: part.id,
      label: part.label,
      size: part.size,
      diameter: clusterDiameter(part.size, largest),
      colour: clusterColour(i),
    },
    classes: ["cluster", ...(shownSize(part, hidden) === 0 ? ["filtered"] : [])],
  }));
  const looseNodes = loose.map((member) => memberNode(member, 0, 0, hidden));
  const edges: ExplorerElement[] = links.map((link) => ({
    group: "edges",
    data: { id: `link:${linkKey(link)}`, source: link.a, target: link.b, weight: link.weight, width: linkWidth(link.weight, heaviest) },
    classes: ["link", ...(strong.has(linkKey(link)) ? [] : ["weak"])],
  }));
  return { elements: [...partNodes, ...looseNodes, ...edges], mode: "parts", drawn: parts.length, total: detail.members.length };
}

export function kindsOfMembers(members: readonly Pick<MapNode, "kind">[]): { kind: string; count: number }[] {
  const counts = new Map<string, number>();
  for (const member of members) counts.set(member.kind, (counts.get(member.kind) ?? 0) + 1);
  return [...counts.entries()].map(([kind, count]) => ({ kind, count })).sort((a, b) => b.count - a.count || a.kind.localeCompare(b.kind));
}

export function stepOrder(elements: readonly ExplorerElement[]): string[] {
  return elements
    .filter((element) => element.group === "nodes" && !element.classes?.includes("kind-hidden"))
    .sort((a, b) => {
      const size = Number(b.data.size ?? b.data.degree ?? 0) - Number(a.data.size ?? a.data.degree ?? 0);
      return size || String(a.data.label ?? "").localeCompare(String(b.data.label ?? ""));
    })
    .map((element) => String(element.data.id));
}
