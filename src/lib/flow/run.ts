import type { RouteTarget } from "../connectors/registry";
import type { CallResult } from "../connectors/service";
import { appliesTo, checkVersion, logoPlacementOf, type BrandRule, type Check, type ImageVerdict } from "../rules/model";
import type { ImageChecker, ImageReader } from "../rules/store";
import { readImageAnswer } from "../rules/store";
import type { Media, Settled } from "../video/timeline";
import { SLOT_OF, TEXT_SLOT, inputsOf, nodeEstimate, outputOf, nodeHashes, runOrder, targetOf, type FlowGraph, type FlowNode, type ModelKind, type OutputTarget } from "./graph";

// A run of a Flow: the nodes in dependency order, each model node as one governed call (brand locks, DLP, the route's
// approvals, level and caps, the sandbox stand-in without a key), the checks on the space's brand rules, compose
// without a model, and the outputs written as deliverable versions or the video cut. A node whose hash did not change
// keeps its last result: a run makes again only what a change reaches. A block stops what depends on it.

export const NODE_STATUSES = ["done", "sandbox", "pending", "pass", "warn", "blocked", "refused", "failed", "stopped", "waiting"] as const;
export type NodeStatus = (typeof NODE_STATUSES)[number];

/** The results a later run keeps when nothing upstream changed. */
const KEPT: readonly NodeStatus[] = ["done", "sandbox", "pass", "warn"];
/** The results that stop what depends on them. */
const STOPS: readonly NodeStatus[] = ["blocked", "refused", "failed", "stopped"];

export interface Finding {
  ruleId: string;
  title: string;
  outcome: "pass" | "block" | "warn" | "unchecked";
  detail: string | null;
  /** The hub task run of an image check still answering. */
  taskId?: string | null;
}

/** A clip of a cut as compose or a video node made it. */
export interface Clip {
  media: Media;
  durationMs: number;
  prompt: string;
  connector: string;
  mode: "sandbox" | "live";
}

export interface CutPlan {
  clips: Clip[];
  voice: (Clip & { text: string }) | null;
  music: Media | null;
}

export interface NodeResult {
  hash: string;
  status: NodeStatus;
  /** The media the node made: an image, a clip, a voice or a music bed. */
  media?: Media | null;
  /** A video node whose connector refused: the input images as moving stills. */
  stills?: Media[];
  /** A cut compose made, or a video node's clip as one. */
  cut?: CutPlan;
  text?: string | null;
  /** The prompt as it left, after the DLP policy masked it. */
  prompt?: string | null;
  connector?: string | null;
  model?: string | null;
  mode?: "sandbox" | "live" | null;
  /** What the call cost, as recorded; the estimate before it ran. */
  costUsd: number;
  estimateUsd: number;
  callId?: string | null;
  jobId?: string | null;
  findings?: Finding[];
  message?: string | null;
  /** An output: the deliverable version or the cut it wrote. */
  versionId?: string | null;
  version?: number | null;
  cutId?: string | null;
  at: string;
  /** Kept from an earlier run: this run did not make it again. */
  reused?: boolean;
}

export type NodeResults = Record<string, NodeResult>;

export interface ModelCall {
  slot: string;
  target: RouteTarget | null;
  prompt: string;
  request: { aspectRatio?: string; durationS?: number; voice?: string; imageUrl?: string };
  inputAssetIds: string[];
}

export interface OutputWrite {
  node: FlowNode;
  format: OutputTarget;
  media: Media | null;
  text: string | null;
  cut: CutPlan | null;
  /** The prompts and model of what is written, for the version's note. */
  note: string;
}

export type OutputDone = { versionId: string; version: number } | { cutId: string } | { error: string; status?: number };

export type WriteResult = { status: "ok"; text: string; taskId: string } | { status: "blocked" } | { status: "unavailable"; reason: string };

export interface FlowRunDeps {
  /** One governed call: the space, the campaign, the person and the level are bound by the caller. */
  call(v: ModelCall): Promise<CallResult>;
  /** The space's brand rules; only the active ones bind. */
  rules: BrandRule[];
  /** Brand Guardian's image checks, on the hub; none without a hub project: image checks stay unchecked. */
  images?: { check: ImageChecker; read: ImageReader };
  /** Place the lock's master logo and the copy on a still, without a model: the composed asset's media. */
  compose(v: {
    base: Media | null;
    logoAssetId: string | null;
    /** The brand lock's white logo, for a dark tone; the master when the lock has none. */
    whiteLogoAssetId?: string | null;
    copy: string[];
    placement: string;
    /** The logo's width and margin as shares of the shorter side, when the lock lays them down. */
    logoSize?: number | null;
    logoMargin?: number | null;
    background?: "auto" | "light" | "dark";
    aspect: string;
    title: string;
  }): Promise<Media>;
  /** A text node's copy written by the language model through the hub, after the DLP policy. */
  write?(v: { slot: string; title: string; brief: string }): Promise<WriteResult>;
  /** Write an output: a deliverable version or the cut. */
  output(v: OutputWrite): Promise<OutputDone>;
  /** The long jobs among `ids` that settled since. */
  settled(ids: string[]): Promise<ReadonlyMap<string, Settled>>;
  route?: (slot: string) => RouteTarget | null;
  campaignId: string;
  now?: () => Date;
}

export interface RunOutcome {
  nodes: NodeResults;
  status: "done" | "blocked" | "pending" | "failed";
  /** What this run's calls cost, and what they were expected to: kept results count nothing. */
  costUsd: number;
  estimateUsd: number;
  made: string[];
}

const round = (n: number) => Math.round(n * 10_000) / 10_000;

/** What a node reads from outside the graph, so a change of a rule makes its checks stale. */
export function ruleSignature(rules: BrandRule[]) {
  return (n: FlowNode): unknown => {
    const sig = (r: BrandRule | undefined) => (r ? { t: r.text, c: r.checks, v: r.onViolation, s: r.status, a: r.assetIds, sc: r.scope } : null);
    if (n.kind === "rule" || n.kind === "lock") return sig(rules.find((r) => r.id === n.config.ruleId));
    if (n.kind === "check") return rules.filter((r) => r.status === "active").map((r) => [r.id, sig(r)]);
    return null;
  };
}

/** The format a check reads its subject as: the output it feeds, else social. */
function formatFor(g: FlowGraph, id: string): string {
  const seen = new Set<string>();
  const stack = [id];
  while (stack.length) {
    const cur = stack.shift()!;
    if (seen.has(cur)) continue;
    seen.add(cur);
    for (const e of g.edges.filter((x) => x.from === cur)) {
      const n = g.nodes.find((x) => x.id === e.to);
      if (n?.kind === "output") return n.config.format === "cut" ? "storyboard" : (n.config.format ?? "social");
      stack.push(e.to);
    }
  }
  return "social";
}

const assetOf = (m: Media | null | undefined) => (m?.kind === "asset" ? m.assetId : null);

/** The media a governed call answered: the asset it stored, a live https address, the sandbox's reference, or the
 * long job it left running. */
function mediaOf(r: Extract<CallResult, { status: "ok" | "sandbox" | "pending" }>): Media {
  if (r.status === "pending" && r.jobId) return { kind: "job", jobId: r.jobId };
  if (r.assetIds[0]) return { kind: "asset", assetId: r.assetIds[0] };
  if (r.url && r.url.startsWith("https://")) return { kind: "url", url: r.url };
  return { kind: "sandbox", ref: (r.url ?? `sandbox://${r.target.connector}/none`).replace(/^sandbox:\/\//, "").slice(0, 300) };
}

/** The earlier results with the long jobs and image checks that settled since filled in. */
export async function settleResults(prev: NodeResults, deps: Pick<FlowRunDeps, "settled" | "images" | "rules">): Promise<NodeResults> {
  const out: NodeResults = { ...prev };
  const jobs = Object.values(prev).filter((r) => r.status === "pending" && r.jobId).map((r) => r.jobId!);
  const done = jobs.length ? await deps.settled(jobs) : new Map<string, Settled>();
  for (const [id, r] of Object.entries(prev)) {
    if (r.status !== "pending") continue;
    if (r.jobId) {
      const s = done.get(r.jobId);
      if (!s || s.media.kind === "job") continue;
      out[id] =
        s.media.kind === "failed"
          ? { ...r, status: "failed", media: null, jobId: null, message: s.media.error }
          : { ...r, status: (s.mode ?? r.mode) === "sandbox" ? "sandbox" : "done", media: s.media, jobId: null, connector: s.connector ?? r.connector, mode: s.mode ?? r.mode };
      if (r.cut && out[id]!.media) out[id] = { ...out[id]!, cut: { ...r.cut, clips: r.cut.clips.map((c) => (c.media.kind === "job" && c.media.jobId === r.jobId ? { ...c, media: out[id]!.media! } : c)) } };
    } else if (r.findings?.some((f) => f.taskId) && deps.images) {
      const findings: Finding[] = [];
      for (const f of r.findings) {
        if (!f.taskId || f.outcome !== "unchecked") {
          findings.push(f);
          continue;
        }
        const run = await deps.images.read(f.taskId);
        if (run.state === "running") findings.push(f);
        else if (run.state === "failed") findings.push({ ...f, taskId: null, detail: run.error });
        else {
          const rule = deps.rules.find((x) => x.id === f.ruleId);
          const answer = readImageAnswer(rule ?? { onViolation: "block" }, run.text);
          findings.push({ ...f, outcome: answer.outcome, detail: answer.detail, taskId: answer.outcome === "unchecked" ? null : f.taskId });
        }
      }
      out[id] = { ...r, findings, ...checkStatus(findings) };
    }
  }
  return out;
}

/** A check's status from its findings: a block stops the flow, an unanswered image check waits, a warning passes. */
function checkStatus(findings: Finding[]): { status: NodeStatus; message: string | null } {
  const blocks = findings.filter((f) => f.outcome === "block");
  if (blocks.length) return { status: "blocked", message: blocks.map((f) => `${f.title}: ${f.detail ?? ""}`).join("; ").slice(0, 500) };
  const waiting = findings.filter((f) => f.outcome === "unchecked");
  if (waiting.some((f) => f.taskId)) return { status: "pending", message: "Brand Guardian is checking the image" };
  if (waiting.length) return { status: "blocked", message: waiting.map((f) => `${f.title}: not checked: ${f.detail ?? "no verdict"}`).join("; ").slice(0, 500) };
  const warns = findings.filter((f) => f.outcome === "warn");
  if (warns.length) return { status: "warn", message: warns.map((f) => `${f.title}: ${f.detail ?? ""}`).join("; ").slice(0, 500) };
  return { status: "pass", message: null };
}

/** Run the flow. `prev` holds the last results of each node; the outcome holds this run's. */
export async function runFlow(g: FlowGraph, prev: NodeResults, deps: FlowRunDeps): Promise<RunOutcome> {
  const now = deps.now ?? (() => new Date());
  const settledPrev = await settleResults(prev, deps);
  const hashes = nodeHashes(g, ruleSignature(deps.rules));
  const results: NodeResults = {};
  const made: string[] = [];
  let costUsd = 0;
  let estimateUsd = 0;

  for (const node of runOrder(g)) {
    const hash = hashes.get(node.id)!;
    const ins = inputsOf(g, node.id);
    const inRes = ins.map((n) => ({ node: n, r: results[n.id]! }));
    const base = { hash, costUsd: 0, estimateUsd: nodeEstimate(node, deps.route), at: now().toISOString() };

    const stop = inRes.find((x) => STOPS.includes(x.r.status));
    if (stop) {
      results[node.id] = { ...base, status: "stopped", message: `stopped: "${stop.node.title}" is ${stop.r.status}` };
      continue;
    }
    const wait = inRes.find((x) => x.r.status === "pending" || x.r.status === "waiting");
    const last = settledPrev[node.id];
    if (last && last.hash === hash && (KEPT.includes(last.status) || last.status === "pending")) {
      results[node.id] = { ...last, reused: true };
      continue;
    }
    if (wait) {
      results[node.id] = { ...base, status: "waiting", message: `waits for "${wait.node.title}"` };
      continue;
    }

    made.push(node.id);
    estimateUsd += base.estimateUsd;
    const r = await runNode(g, node, inRes, base, deps);
    costUsd += r.costUsd;
    results[node.id] = r;
  }

  const status = statusOf(results);
  return { nodes: results, status, costUsd: round(costUsd), estimateUsd: round(estimateUsd), made };
}

/** A run's status from its nodes' results: a block or a refusal first, then a failure, then a wait. */
export function statusOf(nodes: NodeResults): RunOutcome["status"] {
  const all = Object.values(nodes);
  if (all.some((r) => r.status === "blocked" || r.status === "refused")) return "blocked";
  if (all.some((r) => r.status === "failed")) return "failed";
  if (all.some((r) => r.status === "pending" || r.status === "waiting")) return "pending";
  return "done";
}

type In = { node: FlowNode; r: NodeResult };
type Base = Pick<NodeResult, "hash" | "costUsd" | "estimateUsd" | "at">;

const textsOf = (ins: In[]) => ins.filter((x) => x.node.kind === "text" || (x.node.kind === "check" && x.r.text)).map((x) => x.r.text ?? "").filter(Boolean);
const rulesOf = (ins: In[], rules: BrandRule[]) => ins.filter((x) => x.node.kind === "rule").flatMap((x) => rules.filter((r) => r.id === x.node.config.ruleId && r.status === "active"));
const imagesOf = (ins: In[]) => ins.filter((x) => x.r.media && (x.node.kind === "image" || ((x.node.kind === "check" || x.node.kind === "compose") && x.r.media && !x.r.cut))).map((x) => x.r.media!);

async function runNode(g: FlowGraph, node: FlowNode, ins: In[], base: Base, deps: FlowRunDeps): Promise<NodeResult> {
  switch (node.kind) {
    case "text":
      return textNode(node, base, deps);
    case "rule":
    case "lock": {
      const rule = deps.rules.find((r) => r.id === node.config.ruleId);
      if (!rule) return { ...base, status: "failed", message: "the brand rule is not in this space" };
      if (rule.status !== "active") return { ...base, status: "failed", message: `the brand rule "${rule.title}" is ${rule.status}, not active` };
      if (node.kind === "lock" && !rule.assetIds.length) return { ...base, status: "failed", message: `the brand lock "${rule.title}" holds no master file` };
      return { ...base, status: "done", text: rule.text, media: node.kind === "lock" ? { kind: "asset", assetId: rule.assetIds[0]! } : null };
    }
    case "image":
    case "video":
    case "voice":
    case "music":
      return modelNode(node, node.kind, ins, base, deps);
    case "check":
      return checkNode(g, node, ins, base, deps);
    case "compose":
      return composeNode(g, node, ins, base, deps);
    case "output":
      return outputNode(node, ins, base, deps);
  }
}

async function textNode(node: FlowNode, base: Base, deps: FlowRunDeps): Promise<NodeResult> {
  const brief = (node.config.text ?? "").trim();
  // The copy goes out as written: a node left empty stops the flow instead of shipping its title.
  if (!brief) return { ...base, status: "failed", message: node.config.write ? "the brief is empty: say what to write" : "the copy is empty: write the approved copy first" };
  if (!node.config.write) return { ...base, status: "done", text: brief };
  if (!deps.write) return { ...base, status: "failed", message: "no model is available to write the copy" };
  const w = await deps.write({ slot: TEXT_SLOT, title: node.title, brief });
  if (w.status === "blocked") return { ...base, status: "blocked", message: "blocked by the DLP policy", connector: "hub" };
  if (w.status === "unavailable") return { ...base, status: "failed", message: `the model did not write the copy: ${w.reason}`, connector: "hub" };
  return { ...base, status: "done", text: w.text, prompt: brief, connector: "hub", mode: "live", callId: w.taskId };
}

/** The prompt of a model node: its brief, the copy it reads and the rules it keeps, in that order. */
export function promptOf(node: FlowNode, ins: In[], rules: BrandRule[]): string {
  const brief = (node.config.text ?? "").trim() || node.title;
  const copy = textsOf(ins);
  const kept = rulesOf(ins, rules);
  if (node.kind === "voice") return [copy.join("\n") || brief].join("\n");
  return [brief, ...copy.map((c) => `Copy: ${c}`), ...kept.map((r) => `Keep the brand rule "${r.title}": ${r.text}`)].join("\n").slice(0, 8000);
}

async function modelNode(node: FlowNode, kind: ModelKind, ins: In[], base: Base, deps: FlowRunDeps): Promise<NodeResult> {
  const images = imagesOf(ins);
  const prompt = promptOf(node, ins, deps.rules);
  const url = images.find((m) => m.kind === "url");
  const r = await deps.call({
    slot: SLOT_OF[kind],
    target: node.config.target ?? null,
    prompt,
    request: {
      ...(node.config.aspect && (kind === "image" || kind === "video") ? { aspectRatio: node.config.aspect } : {}),
      ...(kind === "video" || kind === "music" ? { durationS: node.config.durationS ?? 8 } : {}),
      ...(kind === "voice" ? { voice: node.config.voice ?? "Kore" } : {}),
      ...(url?.kind === "url" ? { imageUrl: url.url } : {}),
    },
    inputAssetIds: images.map(assetOf).filter((x): x is string => !!x),
  });
  const target = targetOf(node, deps.route);
  if (r.status === "blocked") return { ...base, status: "blocked", prompt: r.inspection.text, callId: r.callId, message: "blocked by the DLP policy", connector: target?.connector ?? null };
  if (r.status === "refused") {
    // A video connector that refuses leaves the input images to move as stills, the way the Video screen places them.
    if (kind === "video" && images.length) {
      return { ...base, status: "done", stills: images, mode: images.some((m) => m.kind === "sandbox") ? "sandbox" : "live", connector: "stills", callId: r.callId, message: `moving stills of ${images.length} image${images.length > 1 ? "s" : ""}: ${r.message}`, prompt };
    }
    return { ...base, status: "refused", callId: r.callId, message: r.message, connector: target?.connector ?? null };
  }
  const media = mediaOf(r);
  return {
    ...base,
    status: r.status === "pending" ? "pending" : r.status === "sandbox" ? "sandbox" : "done",
    media,
    text: r.text,
    prompt: r.inspection.text,
    connector: r.target.connector,
    model: r.target.model,
    mode: r.mode,
    costUsd: r.costUsd,
    callId: r.callId,
    jobId: r.jobId,
    message: r.fallbackFrom ? `fell back from ${r.fallbackFrom.target.connector}: ${r.fallbackFrom.message}` : null,
  };
}

async function checkNode(g: FlowGraph, node: FlowNode, ins: In[], base: Base, deps: FlowRunDeps): Promise<NodeResult> {
  // A check reads every input that is not a rule or a lock: the copy and the media together. It passes on the media
  // when it reads one, the copy otherwise, as outputOf types its edge.
  const subjects = ins.filter((x) => x.node.kind !== "rule" && x.node.kind !== "lock");
  const subject = subjects.find((x) => x.node.kind !== "text") ?? subjects[0];
  if (!subject) return { ...base, status: "failed", message: "the check has nothing to check" };
  const format = formatFor(g, node.id);
  const linked = ins.filter((x) => x.node.kind === "rule" || x.node.kind === "lock").map((x) => x.node.config.ruleId);
  // The rules and locks joined to it; none joined: every active rule of the space that applies to the format.
  const rules = (linked.length ? deps.rules.filter((r) => linked.includes(r.id)) : deps.rules).filter((r) => r.status === "active" && appliesTo(r, format));
  const assetId = assetOf(subject.r.media);
  const join = (v: (string | null | undefined)[]) => [...new Set(v.filter((x): x is string => !!x))].join("\n") || null;
  const text = join(subjects.map((x) => x.r.text));
  const target = { id: node.id, campaignId: deps.campaignId, format, body: text, note: join(subjects.map((x) => x.r.prompt)), assetId };
  // Media with no asset in the library: a sandbox stand-in has nothing to look at, but a live one must not pass unseen.
  const unseen = !assetId && !!(subject.r.media ?? subject.r.stills?.[0]) && subject.r.mode !== "sandbox";
  const findings: Finding[] = [];
  for (const rule of rules) {
    const imageChecks = rule.checks.filter((c): c is Extract<Check, { kind: "image" }> => c.kind === "image");
    const verdicts: ImageVerdict[] = [];
    let taskId: string | null = null;
    if (imageChecks.length && assetId) {
      if (deps.images) {
        const started = await deps.images.check(rule, imageChecks, target);
        taskId = started.taskId;
        verdicts.push({ ruleId: rule.id, versionId: node.id, outcome: "unchecked", detail: started.detail ?? "Brand Guardian is checking the image" });
      }
    }
    const checked = checkVersion(rule, target, verdicts);
    const { outcome, detail } = checked.outcome === "pass" && imageChecks.length && unseen ? { outcome: "unchecked" as const, detail: "the image is not in the asset library, so Brand Guardian cannot look at it" } : checked;
    findings.push({ ruleId: rule.id, title: rule.title, outcome, detail: detail ?? (imageChecks.length && !assetId ? "a sandbox stand-in has no image to check" : null), taskId });
  }
  const { status, message } = checkStatus(findings);
  return { ...base, status, message, findings, media: subject.r.media ?? null, stills: subject.r.stills, cut: subject.r.cut, text, prompt: subject.r.prompt ?? null, connector: subject.r.connector ?? null, mode: subject.r.mode ?? null };
}

const clipOf = (r: NodeResult, ms: number): Clip[] =>
  r.cut ? r.cut.clips : r.stills ? r.stills.map((m) => ({ media: m, durationMs: 3000, prompt: r.prompt ?? "", connector: "stills", mode: r.mode ?? "sandbox" })) : r.media ? [{ media: r.media, durationMs: ms, prompt: r.prompt ?? "", connector: r.connector ?? "flow", mode: r.mode ?? "sandbox" }] : [];

const voiceOf = (r: NodeResult | undefined, ms: number, copy: string | undefined): CutPlan["voice"] =>
  r?.media ? { media: r.media, durationMs: Math.min(30000, ms), prompt: r.prompt ?? "", connector: r.connector ?? "flow", mode: r.mode ?? "sandbox", text: (r.prompt ?? copy ?? "").slice(0, 500) } : null;

async function composeNode(g: FlowGraph, node: FlowNode, ins: In[], base: Base, deps: FlowRunDeps): Promise<NodeResult> {
  const lock = ins.find((x) => x.node.kind === "lock");
  const copy = textsOf(ins);
  if (node.config.mode === "cut") {
    const clips: Clip[] = [];
    const voice: In[] = [];
    const music: In[] = [];
    for (const x of ins) {
      const type = outputOf(x.node, g);
      if (type === "audio") (x.node.kind === "music" ? music : voice).push(x);
      else if (type === "video" || type === "image") clips.push(...clipOf(x.r, type === "video" ? (x.node.config.durationS ?? 6) * 1000 : 3000));
    }
    if (!clips.length) return { ...base, status: "failed", message: "the cut has no clip or still" };
    return {
      ...base,
      status: "done",
      cut: {
        clips: clips.slice(0, 40),
        voice: voiceOf(voice[0]?.r, clips[0]!.durationMs, copy[0]),
        music: music[0]?.r.media ?? null,
      },
      media: lock?.r.media ?? null,
      text: copy.join("\n") || null,
      mode: clips.some((c) => c.mode === "sandbox") ? "sandbox" : "live",
      connector: "compose",
    };
  }
  const still = ins.find((x) => x.node.kind !== "lock" && x.node.kind !== "text" && x.r.media);
  // No model: the lock's master file as it is, the approved copy as it was written.
  const rule = lock ? deps.rules.find((r) => r.id === lock.node.config.ruleId) : undefined;
  const spec = rule ? logoPlacementOf(rule) : null;
  const media = await deps.compose({
    base: still?.r.media ?? null,
    logoAssetId: assetOf(lock?.r.media),
    whiteLogoAssetId: spec?.whiteAssetId ?? null,
    copy,
    placement: spec?.zone ?? node.config.placement ?? "bottom-right",
    logoSize: spec?.sizeShare ?? null,
    logoMargin: spec?.marginShare ?? null,
    background: node.config.background ?? "auto",
    aspect: node.config.aspect ?? "4:5",
    title: node.title,
  });
  if (media.kind === "failed") return { ...base, status: "failed", message: media.error, connector: "compose" };
  return { ...base, status: "done", media, text: copy.join("\n") || null, prompt: still?.r.prompt ?? null, connector: "compose", mode: still?.r.mode === "sandbox" ? "sandbox" : "live" };
}

async function outputNode(node: FlowNode, ins: In[], base: Base, deps: FlowRunDeps): Promise<NodeResult> {
  const x = ins[0];
  if (!x) return { ...base, status: "failed", message: "the output has no input" };
  const format = node.config.format ?? "social";
  const cut = format === "cut" ? (x.r.cut ?? { clips: clipOf(x.r, (x.node.config.durationS ?? 6) * 1000), voice: null, music: null }) : null;
  if (cut && !cut.clips.length) return { ...base, status: "failed", message: "nothing to put on the cut" };
  const note = [`Flow "${node.title}"`, x.r.connector ? `${x.r.connector}${x.r.model ? ` ${x.r.model}` : ""}` : null, x.r.mode === "sandbox" ? "sandbox" : null].filter(Boolean).join(", ");
  const done = await deps.output({ node, format, media: x.r.media ?? null, text: x.r.text ?? null, cut, note });
  if ("error" in done) return { ...base, status: "refused", message: done.error };
  return "cutId" in done ? { ...base, status: "done", cutId: done.cutId, message: `${cut!.clips.length} clips on the cut` } : { ...base, status: "done", versionId: done.versionId, version: done.version };
}
