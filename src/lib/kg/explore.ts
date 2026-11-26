import type { Translate } from "../i18n";
import type { KgClient, KgNode, KgTool } from "./client";
import { KINDS, KIND_KEYS, kindOfNode, nodeId, slugOfNode, type Kind } from "./kinds";

export { KIND_KEYS };

// The Graph agent's answer to a question: search the enterprise graph as the asking person, take the typed nodes of
// the workspace's documents among the hits as seeds, read their neighbourhood two hops out, and find the nodes the
// person may know exist but not read (above their clearance, `locked: true`): those come from the links the
// workspace declared, since the neighbourhood the hub answers holds only what the reader sees.
//
// Only nodes of the workspace's own documents are drawn, and only of the spaces the person is in or of the whole
// enterprise: the hub already keeps a space's nodes to its chat, and kg_docs keeps the drawing to what the app wrote.

export interface Declared {
  slug: string;
  kind: string;
  spaceId: string | null;
  entityId: string;
  links: Record<string, string[]>;
}

export interface SpaceInfo {
  id: string;
  slug: string;
  name: string;
  chatId: number | null;
}

export interface ViewNode {
  id: string;
  kind: Kind;
  name: string;
  locked: boolean;
  /** The brand space's slug; null for a node of the whole enterprise. */
  space: string | null;
  level: string | null;
}

export interface ViewEdge {
  id: string;
  src: string;
  dst: string;
  rel: string;
  /** To or from a locked node: drawn dashed. */
  locked: boolean;
}

export interface KgEvent {
  id: string;
  tool: "kg.search" | "kg.context" | "kg.node" | "access.filter";
  summary: string;
  result: string;
  ms: number;
  cached: boolean;
  ok: boolean;
}

export interface GraphView {
  nodes: ViewNode[];
  edges: ViewEdge[];
  seeds: string[];
  /** The nodes the answer cites, seeds first. */
  cites: string[];
  /** The edges of the answer path, highlighted on the canvas. */
  path: string[];
  withheld: number;
}

export interface ExploreHooks {
  /** A kg call starts: the route streams TOOL_CALL_START. */
  onStart?: (id: string, tool: KgTool, args: Record<string, unknown>) => void;
  /** It ended: the route streams TOOL_CALL_END and its result line. */
  onEvent?: (event: KgEvent) => void;
}

const MAX_SEEDS = 5;
const MAX_LOCKED_PROBES = 8;
const MAX_CITES = 6;

export const edgeId = (src: string, rel: string, dst: string) => `${src}|${rel}|${dst}`;

export function emptyView(): GraphView {
  return { nodes: [], edges: [], seeds: [], cites: [], path: [], withheld: 0 };
}

/** What the explorer knows of the workspace's documents: by slug, with the space slug of each. */
export function indexDeclared(declared: Declared[], spaces: SpaceInfo[]) {
  const spaceById = new Map(spaces.map((s) => [s.id, s]));
  const bySlug = new Map<string, Declared & { kindName: Kind; space: string | null }>();
  for (const d of declared) {
    const kindName = KINDS.find((k) => k === d.kind);
    if (!kindName) continue;
    if (d.spaceId !== null && !spaceById.has(d.spaceId)) continue;
    bySlug.set(d.slug, { ...d, kindName, space: d.spaceId ? spaceById.get(d.spaceId)!.slug : null });
  }
  return bySlug;
}

type Index = ReturnType<typeof indexDeclared>;

/** The typed node a hit or neighbour stands for: its own id, or that of the document (or section) defining it. */
export function typedOf(id: string, index: Index): string | null {
  const slug = slugOfNode(id);
  const d = slug ? index.get(slug) : undefined;
  if (!d) return null;
  const kind = kindOfNode(id);
  if (kind && kind !== d.kindName) return null;
  return nodeId(d.kindName, d.slug);
}

function describe(tool: KgTool, args: Record<string, unknown>): string {
  if (tool === "kg_search") return JSON.stringify(String(args.query ?? ""));
  if (tool === "kg_context") return `${(args.ids as string[]).length} seed(s), hops ${String(args.hops)}`;
  return String(args.id ?? "");
}

const TOOL_NAME = { kg_search: "kg.search", kg_context: "kg.context", kg_node: "kg.node", kg_path: "kg.node" } as const;

/** Answer a question (or open the neighbourhood of `focus`) on the graph the person sees. */
export async function explore(
  client: KgClient,
  question: string,
  index: Index,
  hooks: ExploreHooks = {},
  focus?: string,
): Promise<GraphView> {
  let n = 0;
  async function step<T>(tool: KgTool, args: Record<string, unknown>, run: () => Promise<T>, result: (v: T) => string): Promise<T> {
    const id = `kg${++n}`;
    hooks.onStart?.(id, tool, args);
    const before = client.calls.length;
    try {
      const v = await run();
      const call = client.calls[before];
      hooks.onEvent?.({ id, tool: TOOL_NAME[tool], summary: describe(tool, args), result: result(v), ms: call?.ms ?? 0, cached: call?.cached ?? false, ok: true });
      return v;
    } catch (e) {
      const call = client.calls[before];
      hooks.onEvent?.({ id, tool: TOOL_NAME[tool], summary: describe(tool, args), result: e instanceof Error ? e.message : "error", ms: call?.ms ?? 0, cached: false, ok: false });
      throw e;
    }
  }

  const nodes = new Map<string, ViewNode>();
  const add = (typed: string, raw: Partial<KgNode>, locked: boolean) => {
    const d = index.get(slugOfNode(typed)!)!;
    const had = nodes.get(typed);
    if (had && !had.locked) {
      if (!had.name && raw.name) had.name = raw.name;
      had.level ??= raw.label?.level ?? null;
      return;
    }
    nodes.set(typed, {
      id: typed,
      kind: d.kindName,
      name: locked ? "" : (raw.name ?? ""),
      locked,
      space: d.space,
      level: raw.label?.level ?? had?.level ?? null,
    });
  };
  // A hit on a section names the heading, not the node: only a typed or document node lends its name.
  const named = (raw: KgNode): Partial<KgNode> => (/^plugin\.docs:section:/.test(raw.id) || raw.id.includes("#") ? { label: raw.label } : raw);

  let seeds: string[] = [];
  if (focus) {
    const typed = typedOf(focus, index);
    if (typed) seeds = [typed];
  } else {
    const hits = await step("kg_search", { query: question, limit: 12 }, () => client.search(question, 12), (r) => `${r.length} hits`);
    for (const h of hits) {
      const typed = typedOf(h.id, index);
      if (!typed || seeds.includes(typed)) continue;
      seeds.push(typed);
      add(typed, named(h), false);
      if (seeds.length >= MAX_SEEDS) break;
    }
  }
  if (!seeds.length) return emptyView();

  const ctx = await step("kg_context", { ids: seeds, hops: 2, budget_tokens: 3000 }, () => client.context(seeds, 2), (r) => `${r.nodes.length} nodes`);
  for (const raw of ctx.nodes) {
    const typed = typedOf(raw.id, index);
    if (typed) add(typed, named(raw), false);
  }
  // A seed the context left out (its budget) is still drawn from the search.
  for (const s of seeds) if (!nodes.has(s)) add(s, {}, false);

  const edges = new Map<string, ViewEdge>();
  const link = (src: string, rel: string, dst: string, locked = false) => {
    if (src === dst) return;
    const id = edgeId(src, rel, dst);
    if (!edges.has(id)) edges.set(id, { id, src, dst, rel, locked });
  };
  for (const e of ctx.edges) {
    const src = typedOf(e.src, index);
    const dst = typedOf(e.dst, index);
    if (src && dst && nodes.has(src) && nodes.has(dst) && e.rel !== "defines") link(src, e.rel, dst);
  }

  // The declared links of what is drawn: between drawn nodes they complete the edges the budget left out; to a node
  // not drawn they name a candidate the reader may see only as locked.
  const candidates: { typed: string; from: string; rel: string; out: boolean }[] = [];
  const typedSlug = (slug: string) => {
    const d = index.get(slug);
    return d ? nodeId(d.kindName, d.slug) : null;
  };
  const drawn = [...nodes.keys()];
  const order = [...seeds, ...drawn.filter((id) => !seeds.includes(id))];
  for (const id of order) {
    const d = index.get(slugOfNode(id)!)!;
    for (const [rel, slugs] of Object.entries(d.links)) {
      for (const slug of slugs) {
        const target = typedSlug(slug);
        if (!target) continue;
        if (nodes.has(target)) link(id, rel, target);
        else candidates.push({ typed: target, from: id, rel, out: true });
      }
    }
  }
  for (const d of index.values()) {
    const from = nodeId(d.kindName, d.slug);
    if (nodes.has(from)) continue;
    for (const [rel, slugs] of Object.entries(d.links)) {
      for (const slug of slugs) {
        const target = typedSlug(slug);
        if (target && seeds.includes(target)) candidates.push({ typed: from, from: target, rel, out: false });
      }
    }
  }

  const probed = new Map<string, "locked" | "visible" | "none">();
  let withheld = 0;
  for (const c of candidates) {
    if (!probed.has(c.typed)) {
      if (probed.size >= MAX_LOCKED_PROBES) continue;
      let outcome: "locked" | "visible" | "none" = "none";
      try {
        const got = await step("kg_node", { id: c.typed }, () => client.node(c.typed), (r) => (r.node.locked ? "locked" : "visible"));
        outcome = got.node.locked ? "locked" : "visible";
        add(c.typed, got.node, outcome === "locked");
        if (outcome === "locked") withheld += 1;
      } catch {
        // Not visible at all (another space's chat, or not built yet): it is not drawn.
      }
      probed.set(c.typed, outcome);
    }
    const state = probed.get(c.typed);
    if (state === "none" || state === undefined) continue;
    const locked = state === "locked";
    if (c.out) link(c.from, c.rel, c.typed, locked);
    else link(c.typed, c.rel, c.from, locked);
  }
  if (withheld) {
    hooks.onEvent?.({ id: `kg${++n}`, tool: "access.filter", summary: "", result: `${withheld} withheld`, ms: 0, cached: false, ok: true });
  }

  const cites: string[] = [...seeds];
  for (const e of edges.values()) {
    if (cites.length >= MAX_CITES) break;
    const other = seeds.includes(e.src) ? e.dst : seeds.includes(e.dst) ? e.src : null;
    if (other && !cites.includes(other)) cites.push(other);
  }
  const cited = new Set(cites);
  const path = [...edges.values()]
    .filter((e) => cited.has(e.src) && cited.has(e.dst) && (seeds.includes(e.src) || seeds.includes(e.dst)))
    .map((e) => e.id);

  return { nodes: [...nodes.values()], edges: [...edges.values()], seeds, cites, path, withheld };
}

/** The Graph agent's answer in words: what it found, by kind and space, and what exists but is locked. It reads the
 * graph only; it never says more of a locked node than that it is there. */
export function answerText(view: GraphView, t: Translate, spaceNames: Map<string, string>): string {
  if (!view.seeds.length) return t("graph.answer.none");
  const byId = new Map(view.nodes.map((n) => [n.id, n]));
  const cited = view.cites.map((id) => byId.get(id)!).filter((n) => n && !n.locked);
  const counts = new Map<Kind, number>();
  for (const n of cited) counts.set(n.kind, (counts.get(n.kind) ?? 0) + 1);
  const kinds = [...counts].map(([k, c]) => `${t(KIND_KEYS[k].many)} (${c})`).join(", ");
  const spaces = [...new Set(cited.map((n) => n.space).filter((s): s is string => !!s))].map((s) => spaceNames.get(s) ?? s);
  const lead = byId.get(view.seeds[0]!)!;
  const parts = [
    t("graph.answer.found", { name: lead.name, kinds, count: view.nodes.filter((x) => !x.locked).length }),
  ];
  if (spaces.length) parts.push(t("graph.answer.spaces", { spaces: spaces.join(", ") }));
  if (view.withheld) parts.push(t("graph.answer.locked", { count: view.withheld }));
  return parts.join(" ");
}
