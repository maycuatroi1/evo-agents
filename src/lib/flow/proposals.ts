import { z } from "zod";
import type { Translate } from "../i18n";
import type { MessageKey } from "../i18n/vi";
import type { AnsweredBy } from "../model/answered";
import type { BrandRule } from "../rules/model";
import { FlowEdge, FlowError, FlowNode, NodeConfig, edgeId, inputsOf, modelChoices, newNode, validGraph, type FlowGraph, type NodeKind } from "./graph";

// The crew's proposals on the canvas: Lead, Visual, Producer and Brand Guardian answer what the person asks with
// nodes and edges to add, edges to take out and settings to change. A proposal shows dashed on the canvas until the
// person adds it or drops it; nothing of it runs before. A space with a hub project asks the model (./model.ts); the
// requests are read here deterministically, in Vietnamese or in English, when it has none or the model's call fails,
// so a proposal never depends on a model being reachable.

export const PROPOSAL_AGENTS = ["lead", "visual", "producer", "brand"] as const;
export type ProposalAgent = (typeof PROPOSAL_AGENTS)[number];

export const ProposalOps = z.object({
  add: z.object({ nodes: z.array(FlowNode).max(20), edges: z.array(FlowEdge).max(40) }),
  remove: z.array(z.string().max(90)).max(40).default([]),
  edit: z.array(z.object({ id: z.string().max(40), title: z.string().max(120).optional(), config: NodeConfig.optional() })).max(20).default([]),
});
export type ProposalOps = z.infer<typeof ProposalOps>;

export interface Proposal {
  agent: ProposalAgent;
  message: string;
  ops: ProposalOps;
  /** Who answered: the model through the hub, or this file's rule reader (src/lib/model/answer.ts). */
  by?: AnsweredBy;
}

export interface ProposeContext {
  graph: FlowGraph;
  /** The space's brand rules; only the active ones are proposed. */
  rules: BrandRule[];
  t: Translate;
  /** A fresh node id: the store gives random ones, the tests counters. */
  newId: () => string;
}

export const STEP_X = 260;
export const STEP_Y = 150;

const has = (text: string, re: RegExp) => re.test(text.normalize("NFC").toLowerCase());

const READ = {
  start: /(^|\s)(\/start|bắt đầu|bat dau|start|dựng flow|build (a |the )?flow|tạo flow)/,
  social: /(social|bài đăng|bai dang|post|key visual|\bkv\b|ảnh chính)/,
  video: /(reel|video|clip|thước phim|phim ngắn)/,
  voice: /(voice|giọng đọc|giong doc|lồng tiếng|long tieng|thuyết minh)/,
  music: /(music|nhạc|nhac|soundtrack)/,
  check: /(check|kiểm|kiem|brand ?guardian|tuân thủ|compliance)/,
  rule: /(\/rule|quy tắc|quy tac|\brule)/,
  lock: /(\block\b|logo|khoá|khóa)/,
  model: /(dùng|dung|use|đổi sang|switch to|model)\s+([a-z0-9._ -]{2,40})/,
};

/** The `/node <kind>` the composer offers: one node of that kind. */
const NODE_CMD = /\/node\s+(text|image|video|voice|music|lock|rule|check|compose|output|ảnh|văn bản|giọng|nhạc)/;
const KIND_ALIAS: Record<string, NodeKind> = { ảnh: "image", "văn bản": "text", giọng: "voice", nhạc: "music" };

class Builder {
  readonly nodes: FlowNode[] = [];
  readonly edges: FlowEdge[] = [];
  constructor(
    private readonly ctx: ProposeContext,
    private x: number,
    private readonly y: number,
  ) {}
  node(kind: NodeKind, title: string, config: Partial<FlowNode["config"]> = {}, dy = 0): FlowNode {
    const n = newNode(kind, this.ctx.newId(), { x: this.x, y: this.y + dy * STEP_Y }, title);
    n.config = { ...n.config, ...config };
    this.nodes.push(n);
    return n;
  }
  next() {
    this.x += STEP_X;
  }
  edge(from: FlowNode | string, to: FlowNode | string) {
    const a = typeof from === "string" ? from : from.id;
    const b = typeof to === "string" ? to : to.id;
    this.edges.push({ id: edgeId(a, b), from: a, to: b });
  }
  ops(extra: Partial<ProposalOps> = {}): ProposalOps {
    return { add: { nodes: this.nodes, edges: this.edges }, remove: extra.remove ?? [], edit: extra.edit ?? [] };
  }
}

export const activeLocks = (rules: BrandRule[]) => rules.filter((r) => r.status === "active" && r.kind === "lock" && r.assetIds.length > 0);
export const activeRules = (rules: BrandRule[]) => rules.filter((r) => r.status === "active" && r.kind !== "lock" && r.onViolation === "block");
const onCanvas = (g: FlowGraph, ruleId: string) => g.nodes.some((n) => (n.kind === "rule" || n.kind === "lock") && n.config.ruleId === ruleId);

export function rightOf(g: FlowGraph): { x: number; y: number } {
  if (!g.nodes.length) return { x: 0, y: 0 };
  return { x: Math.max(...g.nodes.map((n) => n.x)) + STEP_X, y: Math.min(...g.nodes.map((n) => n.y)) };
}

/** Lead's starting flow on an empty canvas: the copy and a key visual, the lock's logo composed on it, Brand
 * Guardian's check on the space's rules, and a social deliverable. */
export function starterFlow(ctx: ProposeContext): Proposal {
  const { t } = ctx;
  const b = new Builder(ctx, 0, 0);
  const copy = b.node("text", t("flow.seed.copy"), { text: "" });
  const lock = activeLocks(ctx.rules)[0];
  const lockNode = lock ? b.node("lock", lock.title, { ruleId: lock.id }, 1.4) : null;
  const rules = activeRules(ctx.rules).slice(0, 2);
  const ruleNodes = rules.map((r, i) => b.node("rule", r.title, { ruleId: r.id }, 2.6 + i * 1.1));
  b.next();
  const kv = b.node("image", t("flow.seed.kv"), { text: t("flow.seed.kvBrief"), aspect: "4:5" });
  for (const r of ruleNodes) b.edge(r, kv);
  b.edge(copy, kv);
  b.next();
  const compose = b.node("compose", t("flow.seed.compose"), { mode: "image", placement: "bottom-right", aspect: "4:5" });
  b.edge(kv, compose);
  b.edge(copy, compose);
  if (lockNode) b.edge(lockNode, compose);
  b.next();
  const check = b.node("check", t("flow.seed.check"));
  b.edge(compose, check);
  b.next();
  const out = b.node("output", t("flow.seed.social"), { format: "social" });
  b.edge(check, out);
  return { agent: "lead", message: t("flow.propose.starter", { count: b.nodes.length }), ops: b.ops() };
}

/** Producer's reel: a video from the flow's key visual, a voice-over of the copy, a music bed, composed into a cut,
 * checked, and written to the campaign's video cut. */
function reel(ctx: ProposeContext, text: string): Proposal {
  const { t, graph } = ctx;
  const at = rightOf(graph);
  const b = new Builder(ctx, at.x, at.y + 2 * STEP_Y);
  // The key visual as the model made it: a composed still carries the lock's master and never goes to a model.
  const still = graph.nodes.find((n) => n.kind === "image");
  const copy = graph.nodes.find((n) => n.kind === "text");
  const video = b.node("video", t("flow.seed.video"), { text: t("flow.seed.videoBrief"), aspect: "9:16", durationS: 6 });
  if (still) b.edge(still, video);
  if (copy) b.edge(copy, video);
  const voice = has(text, READ.voice) || copy ? b.node("voice", t("flow.seed.voice"), { voice: "Kore" }, 1) : null;
  if (voice && copy) b.edge(copy, voice);
  const music = b.node("music", t("flow.seed.music"), { text: t("flow.seed.musicBrief"), durationS: 15 }, 2);
  b.next();
  const cut = b.node("compose", t("flow.seed.cut"), { mode: "cut" });
  b.edge(video, cut);
  if (voice) b.edge(voice, cut);
  b.edge(music, cut);
  const lock = graph.nodes.find((n) => n.kind === "lock");
  if (lock) b.edge(lock, cut);
  b.next();
  const check = b.node("check", t("flow.seed.check"));
  b.edge(cut, check);
  b.next();
  const out = b.node("output", t("flow.seed.cutOut"), { format: "cut" });
  b.edge(check, out);
  return { agent: "producer", message: t("flow.propose.reel", { count: b.nodes.length }), ops: b.ops() };
}

/** Brand Guardian's reading of the canvas: an output with no check upstream, a lock or a blocking rule of the space
 * the flow leaves out. Null when the flow keeps them all. */
export function auditFlow(ctx: ProposeContext): Proposal | null {
  const { graph, t } = ctx;
  const at = rightOf(graph);
  const b = new Builder(ctx, at.x, at.y);
  const remove: string[] = [];
  const reasons: string[] = [];

  const checked = (id: string, seen = new Set<string>()): boolean => {
    if (seen.has(id)) return false;
    seen.add(id);
    return inputsOf(graph, id).some((n) => n.kind === "check" || checked(n.id, seen));
  };
  for (const out of graph.nodes.filter((n) => n.kind === "output")) {
    const e = graph.edges.find((x) => x.to === out.id);
    if (!e || checked(out.id)) continue;
    const check = newNode("check", ctx.newId(), { x: out.x - STEP_X / 2, y: out.y + STEP_Y }, t("flow.seed.check"));
    b.nodes.push(check);
    remove.push(e.id);
    b.edge(e.from, check);
    b.edge(check, out);
    reasons.push(t("flow.audit.unchecked", { title: out.title }));
  }

  const compose = graph.nodes.find((n) => n.kind === "compose");
  for (const lock of activeLocks(ctx.rules).filter((r) => !onCanvas(graph, r.id)).slice(0, 2)) {
    if (!compose) break;
    if (graph.edges.some((e) => e.to === compose.id && graph.nodes.find((n) => n.id === e.from)?.kind === "lock")) break;
    const n = b.node("lock", lock.title, { ruleId: lock.id }, b.nodes.length);
    b.edge(n, compose);
    reasons.push(t("flow.audit.lock", { title: lock.title }));
  }

  const checks = [...graph.nodes.filter((n) => n.kind === "check"), ...b.nodes.filter((n) => n.kind === "check")];
  // A check with rules joined reads only those: a blocking rule it leaves out is joined to it.
  const narrowed = checks.filter((c) => inputsOf(graph, c.id).some((n) => n.kind === "rule" || n.kind === "lock"));
  for (const rule of activeRules(ctx.rules).filter((r) => !onCanvas(graph, r.id)).slice(0, 3)) {
    if (!narrowed.length) break;
    const n = b.node("rule", rule.title, { ruleId: rule.id }, b.nodes.length);
    for (const c of narrowed) b.edge(n, c);
    reasons.push(t("flow.audit.rule", { title: rule.title }));
  }

  if (!b.nodes.length) return null;
  return { agent: "brand", message: t("flow.propose.audit", { reasons: reasons.join("; ") }), ops: b.ops({ remove }) };
}

/** What the crew proposes for the person's message. The canvas empty, Lead starts it; an empty answer means the
 * crew has nothing to add and says so. */
export function propose(text: string, ctx: ProposeContext): Proposal[] {
  const { graph, t } = ctx;
  const out: Proposal[] = [];
  const said = text.normalize("NFC").toLowerCase();

  const cmd = said.match(NODE_CMD);
  if (cmd) {
    const kind = (KIND_ALIAS[cmd[1]!] ?? cmd[1]) as NodeKind;
    const at = rightOf(graph);
    const b = new Builder(ctx, at.x, at.y);
    b.node(kind, t(`flow.kind.${kind}` as MessageKey));
    out.push({ agent: kind === "video" || kind === "voice" || kind === "music" ? "producer" : kind === "check" || kind === "rule" || kind === "lock" ? "brand" : kind === "image" || kind === "compose" ? "visual" : "lead", message: t("flow.propose.node", { kind: t(`flow.kind.${kind}` as MessageKey) }), ops: b.ops() });
    return out;
  }

  if (!graph.nodes.length || has(said, READ.start)) {
    const start = starterFlow(ctx);
    out.push(start);
    const merged = { ...ctx, graph: applyOps(graph, start.ops).graph };
    if (has(said, READ.video)) out.push(reel(merged, said));
    return out;
  }

  if (has(said, READ.video)) out.push(reel(ctx, said));
  else {
    const at = rightOf(graph);
    const b = new Builder(ctx, at.x, at.y + STEP_Y);
    const copy = graph.nodes.find((n) => n.kind === "text");
    if (has(said, READ.voice)) {
      const v = b.node("voice", t("flow.seed.voice"), { voice: "Kore" });
      if (copy) b.edge(copy, v);
    }
    if (has(said, READ.music)) b.node("music", t("flow.seed.music"), { text: t("flow.seed.musicBrief"), durationS: 15 }, 1);
    if (b.nodes.length) out.push({ agent: "producer", message: t("flow.propose.audio", { count: b.nodes.length }), ops: b.ops() });
  }

  const model = said.match(READ.model);
  if (model) {
    const wanted = model[2]!.trim();
    const kinds = ["image", "video", "voice", "music"] as const;
    const edit: ProposalOps["edit"] = [];
    let label = "";
    for (const kind of kinds) {
      const choice = modelChoices(kind).find((c) => wanted.includes(c.connector) || wanted.includes(c.model.toLowerCase()) || c.label.toLowerCase().includes(wanted));
      if (!choice) continue;
      label = choice.label;
      for (const n of graph.nodes.filter((x) => x.kind === kind)) edit.push({ id: n.id, config: { ...n.config, target: { connector: choice.connector, model: choice.model } } });
    }
    if (edit.length) out.push({ agent: "visual", message: t("flow.propose.model", { model: label, count: edit.length }), ops: { add: { nodes: [], edges: [] }, remove: [], edit } });
  }

  if (has(said, READ.check) || has(said, READ.rule) || has(said, READ.lock) || out.length) {
    const audit = auditFlow({ ...ctx, graph: out.reduce((g, p) => applyOps(g, p.ops).graph, graph) });
    if (audit) out.push(audit);
  }
  if (has(said, READ.rule)) {
    const at = rightOf(graph);
    const b = new Builder(ctx, at.x, at.y + 3 * STEP_Y);
    const pending = out.flatMap((p) => p.ops.add.nodes);
    for (const rule of activeRules(ctx.rules).filter((r) => !onCanvas(graph, r.id) && !pending.some((n) => n.config.ruleId === r.id)).slice(0, 3)) b.node("rule", rule.title, { ruleId: rule.id }, b.nodes.length);
    if (b.nodes.length) out.push({ agent: "brand", message: t("flow.propose.rules", { count: b.nodes.length }), ops: b.ops() });
  }
  return out;
}

/** The graph with a proposal's operations applied, then made valid: an edge that does not hold is dropped and
 * named. A node id already on the canvas is refused: the proposal is stale. */
export function applyOps(g: FlowGraph, ops: ProposalOps): { graph: FlowGraph; dropped: FlowEdge[] } {
  for (const n of ops.add.nodes) if (g.nodes.some((x) => x.id === n.id)) throw new FlowError(409, `node ${n.id} is already on the canvas`);
  const nodes = g.nodes.map((n) => {
    const e = ops.edit.find((x) => x.id === n.id);
    return e ? { ...n, ...(e.title !== undefined ? { title: e.title } : {}), ...(e.config ? { config: e.config } : {}) } : n;
  });
  const edges = [...g.edges.filter((e) => !ops.remove.includes(e.id)), ...ops.add.edges];
  return validGraph({ nodes: [...nodes, ...ops.add.nodes], edges });
}
