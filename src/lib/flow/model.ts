import { z } from "zod";
import { answerWith, type AnsweredBy, type ModelAsk } from "../model/answer";
import { NODE_KINDS, NodeConfig, edgeId, modelChoices, newNode, isModelKind, type FlowEdge, type FlowGraph, type FlowNode } from "./graph";
import { PROPOSAL_AGENTS, ProposalOps, STEP_X, STEP_Y, activeLocks, activeRules, applyOps, propose, rightOf, type Proposal, type ProposeContext } from "./proposals";

// The crew's proposals on the Flow canvas, answered by the model: Lead's task run of the space's hub project reads the
// canvas, the space's active rules and the person's message, and answers proposals of nodes to add (by a reference of
// its own), edges, edges to take out and settings to change. The answer is checked before anything reaches the canvas:
// the schema, the node kinds, a rule or lock node naming an active rule of the space, a model the node kind offers,
// edges between nodes that exist and that the canvas's port types allow. The app gives every node its id and place; a
// proposal still shows dashed until the person adds it.

const Ref = z.string().min(1).max(40);

const ModelNode = z.object({
  ref: Ref,
  kind: z.enum(NODE_KINDS),
  title: z.string().min(1).max(120),
  config: z.record(z.string(), z.unknown()).optional(),
});

const ModelProposal = z.object({
  agent: z.enum(PROPOSAL_AGENTS),
  message: z.string().trim().min(1).max(600),
  add: z.object({ nodes: z.array(ModelNode).max(20).default([]), edges: z.array(z.object({ from: Ref, to: Ref })).max(40).default([]) }).default({ nodes: [], edges: [] }),
  remove: z.array(z.string().max(90)).max(40).default([]),
  edit: z.array(z.object({ id: z.string().max(40), title: z.string().max(120).optional(), config: z.record(z.string(), z.unknown()).optional() })).max(20).default([]),
});

export const ModelProposals = z.object({ proposals: z.array(ModelProposal).max(6) });

/** The task Lead's run gets: the canvas, the rules it may use, the message and the answer's shape. */
export function flowTask(text: string, ctx: ProposeContext): string {
  const { graph, rules } = ctx;
  const nodes = graph.nodes.map((n) => `- ${n.id} (${n.kind}) "${n.title}"${n.config.ruleId ? ` rule ${n.config.ruleId}` : ""}`).join("\n") || "(empty canvas)";
  const edges = graph.edges.map((e) => `- ${e.id}: ${e.from} -> ${e.to}`).join("\n") || "(none)";
  const usable = [...activeLocks(rules), ...activeRules(rules)].map((r) => `- ${r.id} (${r.kind === "lock" ? "lock" : "rule"}) "${r.title}"`).join("\n") || "(none)";
  const models = (["image", "video", "voice", "music"] as const).map((k) => `- ${k}: ${modelChoices(k).map((c) => `${c.connector}/${c.model}`).join(", ")}`).join("\n");
  return [
    "You are the Lead of a brand's creative crew, working on the campaign's Flow canvas with Visual, Producer and Brand Guardian.",
    "Propose changes to the canvas for the person's message. Nothing you propose runs: the person adds or drops each proposal.",
    "",
    `Node kinds: ${NODE_KINDS.join(", ")}. A text node is copy; image, video, voice and music call a model; a lock carries the`,
    "brand's master logo into compose only; a rule feeds a check or a model node; compose joins a still or a cut; check",
    "is Brand Guardian's check; output writes a deliverable. Every output must have a check upstream.",
    "",
    "Canvas nodes:",
    nodes,
    "Canvas edges:",
    edges,
    "Active brand rules and locks of the space (a rule or lock node must name one as config.ruleId):",
    usable,
    "Models a node may target (config.target {connector, model}):",
    models,
    "",
    "Person's message:",
    text.slice(0, 4000),
    "",
    'Answer with one JSON object only: {"proposals": [{"agent": "lead|visual|producer|brand", "message": "<one or two',
    'sentences in the language of the message>", "add": {"nodes": [{"ref": "<your id>", "kind": "<kind>", "title": "<title>",',
    '"config": {}}], "edges": [{"from": "<ref or canvas node id>", "to": "<ref or canvas node id>"}]}, "remove": ["<canvas',
    'edge id>"], "edit": [{"id": "<canvas node id>", "title": "<new title>", "config": {}}]}]}. At most 6 proposals; an',
    'empty list when the canvas needs nothing.',
  ].join("\n");
}

function configOf(raw: Record<string, unknown> | undefined, kind: FlowNode["kind"], ctx: ProposeContext, base: NodeConfig): NodeConfig | null {
  const parsed = NodeConfig.safeParse({ ...base, ...(raw ?? {}) });
  if (!parsed.success) return null;
  const c = { ...parsed.data };
  if (kind === "rule" || kind === "lock") {
    const usable = kind === "lock" ? activeLocks(ctx.rules) : activeRules(ctx.rules);
    if (!c.ruleId || !usable.some((r) => r.id === c.ruleId)) return null;
  } else delete c.ruleId;
  if (c.target) {
    if (!isModelKind(kind) || !modelChoices(kind).some((m) => m.connector === c.target!.connector && m.model === c.target!.model)) delete c.target;
  }
  return c;
}

/** The model's answer as proposals the canvas can take, or null when it does not hold. Each node gets a fresh id and
 * a place right of the canvas; an edge that does not hold is left out, and a proposal left with nothing is dropped. */
export function checkModelProposals(json: unknown, ctx: ProposeContext): Proposal[] | null {
  const parsed = ModelProposals.safeParse(json);
  if (!parsed.success) return null;
  const out: Proposal[] = [];
  let graph: FlowGraph = ctx.graph;
  let placed = 0;
  for (const p of parsed.data.proposals) {
    const at = rightOf(graph);
    const ids = new Map<string, string>();
    const nodes: FlowNode[] = [];
    for (const m of p.add.nodes) {
      if (ids.has(m.ref)) continue;
      const id = ctx.newId();
      const n = newNode(m.kind, id, { x: at.x + (placed % 4) * STEP_X, y: at.y + Math.floor(placed / 4) * STEP_Y }, m.title);
      const config = configOf(m.config, m.kind, ctx, n.config);
      if (!config) continue;
      n.config = config;
      ids.set(m.ref, id);
      nodes.push(n);
      placed += 1;
    }
    const known = (ref: string) => ids.get(ref) ?? (graph.nodes.some((n) => n.id === ref) ? ref : null);
    const edges: FlowEdge[] = [];
    for (const e of p.add.edges) {
      const from = known(e.from);
      const to = known(e.to);
      if (!from || !to || from === to) continue;
      const id = edgeId(from, to);
      if (!edges.some((x) => x.id === id) && !graph.edges.some((x) => x.id === id)) edges.push({ id, from, to });
    }
    const remove = p.remove.filter((id) => graph.edges.some((e) => e.id === id));
    const edit: ProposalOps["edit"] = [];
    for (const e of p.edit) {
      const n = graph.nodes.find((x) => x.id === e.id);
      if (!n) continue;
      const config = e.config ? configOf(e.config, n.kind, ctx, n.config) : undefined;
      if (config === null) continue;
      edit.push({ id: n.id, ...(e.title ? { title: e.title } : {}), ...(config ? { config } : {}) });
    }
    const ops = ProposalOps.safeParse({ add: { nodes, edges }, remove, edit });
    if (!ops.success) continue;
    let applied: ReturnType<typeof applyOps>;
    try {
      applied = applyOps(graph, ops.data);
    } catch {
      continue;
    }
    // The edges the canvas's port types refuse are left out of the proposal, not added and dropped later.
    const kept = { ...ops.data, add: { nodes: ops.data.add.nodes, edges: ops.data.add.edges.filter((e) => !applied.dropped.some((d) => d.id === e.id)) } };
    if (!kept.add.nodes.length && !kept.add.edges.length && !kept.remove.length && !kept.edit.length) continue;
    out.push({ agent: p.agent, message: p.message, ops: kept });
    graph = applyOps(graph, kept).graph;
  }
  return out;
}

export type FlowAsk = Omit<ModelAsk<Proposal[]>, "task" | "check" | "who" | "title">;

/** What the crew proposes for the person's message: the model's answer when the space has a hub project and the
 * answer holds, the rule reader's otherwise; each proposal says who answered. */
export async function proposeFlow(text: string, ctx: ProposeContext, ask: FlowAsk): Promise<{ proposals: Proposal[]; by: AnsweredBy }> {
  const { value, by } = await answerWith<Proposal[]>(
    { ...ask, who: "lead", title: "Lead: proposals on the Flow canvas", task: flowTask(text, ctx), input: { surface: "flow", ...(ask.input ?? {}) }, check: (json) => checkModelProposals(json, ctx) },
    () => propose(text, ctx),
  );
  return { proposals: value.map((p) => ({ ...p, by })), by };
}
