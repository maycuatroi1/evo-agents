import type { components } from "@/lib/api/schema";

type Schemas = components["schemas"];
export type SystemOut = Schemas["SystemOut"];
export type SystemSummary = Schemas["SystemSummary"];
export type SystemWritten = Schemas["SystemWritten"];
export type SystemChecked = Schemas["SystemChecked"];
export type SystemProblem = Schemas["ProblemOut"];
export type SystemPin = Schemas["Pin"];
export type TraceSummary = Schemas["TraceSummary"];
export type TraceOut = Schemas["TraceOut"];
export type TraceSpan = Schemas["SpanOut"];

export const SCHEMA = "evo-agent-system/1";
export const NODE_KINDS = ["entry", "agent", "kg", "curator", "orchestrator", "service"] as const;
export type NodeKind = (typeof NODE_KINDS)[number];
export const PINNED_KINDS: readonly NodeKind[] = ["agent", "orchestrator"];
export const SINGLE_KINDS: readonly NodeKind[] = ["entry", "curator", "orchestrator"];
export const SERVICES = ["app", "feed", "schedule"] as const;
export type Service = (typeof SERVICES)[number];
export const EDGE_ENDS = {
  interacts: [["entry", "agent"], ["agent"]],
  uses_kg: [["agent"], ["kg"]],
  optimizes: [["curator"], ["agent", "kg"]],
  orchestrates: [["orchestrator"], ["agent"]],
  escalates: [["agent"], ["orchestrator"]],
  feeds: [["service"], ["service", "agent"]],
  delivers: [["agent"], ["service"]],
} as const satisfies Record<string, readonly [readonly NodeKind[], readonly NodeKind[]]>;
export type EdgeKind = keyof typeof EDGE_ENDS;
export const EDGE_KINDS = Object.keys(EDGE_ENDS) as EdgeKind[];

export const SLUG = /^[a-z0-9][a-z0-9-]{0,62}$/;
export const RESERVED_SLUGS = ["validate"];
export const MAX_NAME_CHARS = 80;
export const MAX_PURPOSE_CHARS = 2000;
export const MAX_LABEL_CHARS = 80;
export const MAX_DESCRIPTION_CHARS = 500;
export const MAX_NODES = 100;

export type Position = { x: number; y: number };
export type SpecNode = {
  id: string;
  kind: NodeKind;
  label?: string;
  position: Position;
  profile?: string;
  version?: number | null;
  graph?: string;
  service?: Service;
  detail?: string;
};
export type SpecEdge = { from: string; to: string; kind: EdgeKind; description: string };
export const UNLIMITED_RUNS = 0;

export const UNLIMITED_USD = 0;
export type Limits = Partial<Record<"trace_usd" | "trace_runs" | "daily_usd" | "idle_minutes_hub" | "idle_minutes_worker" | "ops_daily_usd", number>>;
export type Ops = { enabled?: boolean; debounce_minutes?: number; max_items?: number };
export type Spec = {
  schema: string;
  name: string;
  purpose: string;
  limits?: Limits;
  ops?: Ops;
  nodes: SpecNode[];
  edges: SpecEdge[];
};

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null && !Array.isArray(value);

export function specOf(raw: unknown): Spec {
  const spec = isRecord(raw) ? raw : {};
  const nodes = Array.isArray(spec.nodes) ? spec.nodes.filter(isRecord) : [];
  const edges = Array.isArray(spec.edges) ? spec.edges.filter(isRecord) : [];
  return {
    schema: SCHEMA,
    name: typeof spec.name === "string" ? spec.name : "",
    purpose: typeof spec.purpose === "string" ? spec.purpose : "",
    ...(isRecord(spec.limits) ? { limits: spec.limits as Limits } : {}),
    ...(isRecord(spec.ops) ? { ops: spec.ops as Ops } : {}),
    nodes: nodes.map((node) => {
      const position = isRecord(node.position) ? node.position : {};
      const out: SpecNode = {
        id: String(node.id ?? ""),
        kind: (NODE_KINDS as readonly string[]).includes(String(node.kind)) ? (node.kind as NodeKind) : "agent",
        position: { x: Number(position.x ?? 0) || 0, y: Number(position.y ?? 0) || 0 },
      };
      if (typeof node.label === "string" && node.label) out.label = node.label;
      if (typeof node.profile === "string") out.profile = node.profile;
      if (typeof node.version === "number") out.version = node.version;
      if (typeof node.graph === "string") out.graph = node.graph;
      if ((SERVICES as readonly string[]).includes(String(node.service))) out.service = node.service as Service;
      if (typeof node.detail === "string" && node.detail) out.detail = node.detail;
      return out;
    }),
    edges: edges.map((edge) => ({
      from: String(edge.from ?? ""),
      to: String(edge.to ?? ""),
      kind: (EDGE_KINDS as string[]).includes(String(edge.kind)) ? (edge.kind as EdgeKind) : "interacts",
      description: typeof edge.description === "string" ? edge.description : "",
    })),
  };
}

export function specBody(spec: Spec): Record<string, unknown> {
  return {
    schema: SCHEMA,
    name: spec.name.trim(),
    purpose: spec.purpose.trim(),
    ...(spec.limits ? { limits: spec.limits } : {}),
    ...(spec.ops ? { ops: spec.ops } : {}),
    nodes: spec.nodes.map((node) => ({
      id: node.id,
      kind: node.kind,
      ...(node.label ? { label: node.label } : {}),
      position: { x: Math.round(node.position.x), y: Math.round(node.position.y) },
      ...(PINNED_KINDS.includes(node.kind) ? { profile: node.profile ?? "", ...(node.version ? { version: node.version } : {}) } : {}),
      ...(node.kind === "kg" ? { graph: node.graph ?? "default" } : {}),
      ...(node.kind === "service" ? { service: node.service ?? "app", ...(node.detail?.trim() ? { detail: node.detail.trim() } : {}) } : {}),
    })),
    edges: spec.edges.map((edge) => ({ from: edge.from, to: edge.to, kind: edge.kind, description: edge.description.trim() })),
  };
}

export function newSpec(name: string): Spec {
  return { schema: SCHEMA, name: name.trim(), purpose: "", nodes: [{ id: "entry", kind: "entry", position: { x: 0, y: 0 } }], edges: [] };
}

export function nextSystemNumber(taken: Iterable<string>): number {
  const held = new Set(taken);
  let n = 1;
  while (held.has(`system-${n}`)) n += 1;
  return n;
}

export function slugProblem(slug: string): "pattern" | "reserved" | null {
  if (!SLUG.test(slug)) return "pattern";
  if (RESERVED_SLUGS.includes(slug)) return "reserved";
  return null;
}

export function slugOf(name: string): string {
  return name
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/đ/gi, "d")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 63)
    .replace(/-+$/, "");
}

export function fits(kind: EdgeKind, from: NodeKind, to: NodeKind): boolean {
  const [starts, ends] = EDGE_ENDS[kind];
  return (starts as readonly NodeKind[]).includes(from) && (ends as readonly NodeKind[]).includes(to);
}

export type Join = { kind: EdgeKind; from: string; to: string };

export function joins(spec: Spec, a: string, b: string): Join[] {
  if (a === b) return [];
  const kindOf = new Map(spec.nodes.map((node) => [node.id, node.kind]));
  const ka = kindOf.get(a);
  const kb = kindOf.get(b);
  if (!ka || !kb) return [];
  const found: Join[] = [];
  for (const kind of EDGE_KINDS) {
    for (const [from, to, kf, kt] of [
      [a, b, ka, kb],
      [b, a, kb, ka],
    ] as const) {
      if (!fits(kind, kf, kt)) continue;
      if (spec.edges.some((edge) => edge.from === from && edge.to === to && edge.kind === kind)) continue;
      if (kind === "interacts" && kf === "entry" && spec.edges.some((edge) => edge.from === from && edge.kind === "interacts")) continue;
      if (!found.some((join) => join.kind === kind && join.from === from)) found.push({ kind, from, to });
    }
  }
  return found;
}

export function freeId(spec: Spec, base: string): string {
  const stem = base.replace(/[^A-Za-z0-9_.-]+/g, "-").replace(/^[^A-Za-z0-9]+/, "").slice(0, 50) || "node";
  const taken = new Set(spec.nodes.map((node) => node.id));
  if (!taken.has(stem)) return stem;
  for (let n = 2; ; n += 1) if (!taken.has(`${stem}-${n}`)) return `${stem}-${n}`;
}

export function canAdd(spec: Spec, kind: NodeKind): boolean {
  if (spec.nodes.length >= MAX_NODES) return false;
  return !SINGLE_KINDS.includes(kind) || !spec.nodes.some((node) => node.kind === kind);
}

export function placeFor(spec: Spec): Position {
  if (!spec.nodes.length) return { x: 0, y: 0 };
  const right = Math.max(...spec.nodes.map((node) => node.position.x));
  const top = Math.min(...spec.nodes.map((node) => node.position.y));
  return { x: right + 260, y: top };
}

export function withoutNode(spec: Spec, id: string): Spec {
  return { ...spec, nodes: spec.nodes.filter((node) => node.id !== id), edges: spec.edges.filter((edge) => edge.from !== id && edge.to !== id) };
}

export function withNode(spec: Spec, id: string, patch: Partial<SpecNode>): Spec {
  return { ...spec, nodes: spec.nodes.map((node) => (node.id === id ? { ...node, ...patch } : node)) };
}

export function withEdge(spec: Spec, index: number, patch: Partial<SpecEdge> | null): Spec {
  if (patch === null) return { ...spec, edges: spec.edges.filter((_, at) => at !== index) };
  return { ...spec, edges: spec.edges.map((edge, at) => (at === index ? { ...edge, ...patch } : edge)) };
}

export function usedGraphs(spec: Spec, id: string): string[] {
  return spec.edges.filter((edge) => edge.from === id && edge.kind === "uses_kg").map((edge) => edge.to);
}

export function sameSpec(a: Spec, b: Spec): boolean {
  return JSON.stringify(specBody(a)) === JSON.stringify(specBody(b));
}

export type PlacedProblems = { nodes: Map<string, SystemProblem[]>; edges: Map<number, SystemProblem[]>; system: SystemProblem[] };

export function placeProblems(problems: readonly SystemProblem[]): PlacedProblems {
  const placed: PlacedProblems = { nodes: new Map(), edges: new Map(), system: [] };
  for (const problem of problems) {
    if (problem.edge !== null && problem.edge !== undefined) placed.edges.set(problem.edge, [...(placed.edges.get(problem.edge) ?? []), problem]);
    else if (problem.node) placed.nodes.set(problem.node, [...(placed.nodes.get(problem.node) ?? []), problem]);
    else placed.system.push(problem);
  }
  return placed;
}

export function worst(problems: readonly SystemProblem[] | undefined): "error" | "warning" | null {
  if (!problems?.length) return null;
  return problems.some((problem) => problem.level === "error") ? "error" : "warning";
}

export function outdated(node: SpecNode, latest: ReadonlyMap<string, number>): number | null {
  if (!PINNED_KINDS.includes(node.kind) || !node.profile || !node.version) return null;
  const newest = latest.get(node.profile);
  return newest !== undefined && newest > node.version ? newest : null;
}

export const HISTORY = 100;
export type History = { past: Spec[]; present: Spec; future: Spec[] };

export const historyOf = (spec: Spec): History => ({ past: [], present: spec, future: [] });

export function push(history: History, next: Spec): History {
  if (sameSpec(history.present, next) && JSON.stringify(history.present) === JSON.stringify(next)) return history;
  return { past: [...history.past, history.present].slice(-HISTORY), present: next, future: [] };
}

export function renamed(history: History, name: string): History {
  const named = (spec: Spec): Spec => ({ ...spec, name });
  return { past: history.past.map(named), present: named(history.present), future: history.future.map(named) };
}

export function onlyRenamed(before: Spec, next: Spec): boolean {
  return sameSpec({ ...next, name: before.name }, before);
}

export function undo(history: History): History {
  const previous = history.past.at(-1);
  if (!previous) return history;
  return { past: history.past.slice(0, -1), present: previous, future: [history.present, ...history.future] };
}

export function redo(history: History): History {
  const [next, ...rest] = history.future;
  if (!next) return history;
  return { past: [...history.past, history.present], present: next, future: rest };
}
