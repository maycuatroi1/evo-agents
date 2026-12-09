import { GetObjectCommand } from "@aws-sdk/client-s3";
import { and, eq, inArray } from "drizzle-orm";
import type { Db } from "@/db/client";
import { assets, brandRules } from "@/db/schema";
import { refuseWithout } from "../access/guard";
import { snapshotOf, threadOf, type ThreadStore } from "../agui/store";
import { serviceDeps } from "../connectors/jobs";
import { SPACE_LEVEL, type RouteTarget } from "../connectors/registry";
import { governedCall, verdictFor, type ConnectorStore } from "../connectors/service";
import { unusableAssets } from "../assets/store";
import { pgConnectorStore } from "../connectors/store";
import type { Campaign } from "../create/store";
import { createVersion } from "../create/versions";
import { bucket } from "../dam/bucket";
import { presignDownload } from "../dam/s3";
import type { HubCall } from "../dlp";
import type { Translate } from "../i18n";
import { answerLine, askModel, type AnsweredBy } from "../model/answer";
import { brandImageAsk } from "../rules/checker";
import type { BrandRule } from "../rules/model";
import { asRule } from "../rules/store";
import type { Session } from "../session";
import type { ToolLine } from "../video/agent";
import { settledJobs } from "../video/jobs";
import { changeCut, ensureCut } from "../video/store";
import { FLOW_PREFIX, postExchange, videoChat } from "../video/thread";
import { MAX_SHOT_MS, MIN_SHOT_MS, TimelineError, addShot, setMusic, setVoice, type Media } from "../video/timeline";
import { TONE_STAND_IN, composeSvg, isDarkTone, type Embedded } from "./compose";
import { MODEL_KINDS, SLOT_OF, flowEstimate, isModelKind, modelChoices, nodeEstimate, readGraph, staleNodes, targetOf, type FlowGraph, type ModelChoice, type ModelKind } from "./graph";
import { proposeFlow } from "./model";
import { ruleSignature, runFlow, settleResults, statusOf, type FlowRunDeps, type NodeResults, type OutputDone, type OutputWrite, type RunOutcome } from "./run";
import { addProposals, ensureFlow, failRun, finishRun, keepResults, lastResults, openProposals, runsOf, startRun, type FlowRow } from "./store";

// The Flow screen's server half: the deps a run takes in this app (governed calls, the space's brand rules, Brand
// Guardian's image checks, compose from the bucket, outputs as versions or the cut), the view it reads in one request,
// and the crew's proposals written to the campaign's thread.

/** The largest image compose embeds: a master logo or a key visual, not a video. */
const MAX_EMBED = 24 * 1024 * 1024;

export interface FlowActor {
  session: Session;
  memberId: string;
  hub: HubCall | null;
}

export async function spaceRules(d: Db, spaceId: string): Promise<BrandRule[]> {
  return (await d.select().from(brandRules).where(eq(brandRules.spaceId, spaceId))).map(asRule);
}

/** The primary model of each model node's route, as the routing table holds it now. */
async function routesOf(store: ConnectorStore): Promise<(slot: string) => RouteTarget | null> {
  const routes = new Map<string, RouteTarget | null>();
  for (const kind of MODEL_KINDS) routes.set(SLOT_OF[kind], (await store.route(SLOT_OF[kind])).primary);
  return (slot) => routes.get(slot) ?? null;
}

async function readAsset(d: Db, spaceId: string, assetId: string): Promise<Embedded | null> {
  const [a] = await d
    .select({ key: assets.objectKey, contentType: assets.contentType, size: assets.size })
    .from(assets)
    .where(and(eq(assets.id, assetId), eq(assets.spaceId, spaceId), eq(assets.status, "ready")));
  if (!a || !a.contentType.startsWith("image/") || Number(a.size) > MAX_EMBED) return null;
  const b = await bucket();
  const res = await b.s3.send(new GetObjectCommand({ Bucket: b.bucket, Key: a.key }));
  if (!res.Body) return null;
  return { bytes: await res.Body.transformToByteArray(), contentType: a.contentType };
}

const clampShot = (ms: number) => Math.max(MIN_SHOT_MS, Math.min(MAX_SHOT_MS, Math.round(ms)));

/** Write an output: a deliverable version through the artboard's own path (the Execute gate, the next number, a new
 * round of the sign-off, the thread), or the clips, voice-over and music of a cut on the campaign's video cut. */
async function writeOutput(d: Db, campaign: Campaign, actor: FlowActor, w: OutputWrite): Promise<OutputDone> {
  if (w.format === "cut") {
    const refused = await refuseWithout(actor.session, "video", `${campaign.title}: flow cut`);
    if (refused) return { error: "your permission profile does not allow this (video)", status: 403 };
    const cut = await ensureCut(d, campaign, actor.memberId);
    const at = new Date().toISOString();
    try {
      const next = await changeCut(d, cut.id, (t) => {
        let out = t;
        const ids: string[] = [];
        for (const [i, c] of w.cut!.clips.entries()) {
          const id = crypto.randomUUID();
          ids.push(id);
          out = addShot(out, {
            id,
            title: `${w.node.title} ${i + 1}`.slice(0, 120),
            caption: i === 0 ? (w.text ?? "").slice(0, 500) : "",
            brief: c.prompt.slice(0, 2000),
            version: { n: 1, op: c.connector === "stills" ? "asset" : "generate", agent: c.connector === "stills" ? "producer" : "visual", connector: c.connector.slice(0, 40), mode: c.mode, prompt: c.prompt.slice(0, 8000), media: c.media, durationMs: clampShot(c.durationMs), findings: [], note: w.note.slice(0, 2000), at },
          });
        }
        const v = w.cut!.voice;
        if (v && ids[0]) {
          out = setVoice(out, [ids[0]], [{ id: crypto.randomUUID(), shotId: ids[0], text: v.text.slice(0, 500), offsetMs: 0, durationMs: clampShot(v.durationMs), connector: v.connector.slice(0, 40), voice: "Kore", mode: v.mode, prompt: v.prompt.slice(0, 4000), media: v.media, at }]);
        }
        if (w.cut!.music) out = setMusic(out, { media: w.cut!.music, name: `${w.node.title}`.slice(0, 200) });
        return { timeline: out };
      });
      return { cutId: next.id };
    } catch (e) {
      if (e instanceof TimelineError) return { error: e.message, status: e.status };
      throw e;
    }
  }
  const assetId = w.media?.kind === "asset" ? w.media.assetId : undefined;
  const body = w.format === "pr" ? (w.text ?? "") : assetId ? undefined : [w.media?.kind === "sandbox" ? `[sandbox] ${w.media.ref}` : null, w.text].filter(Boolean).join("\n");
  const made = await createVersion(d, campaign, actor.session, { format: w.format, ...(assetId ? { assetId } : {}), ...(body !== undefined ? { body: body.slice(0, 64_000) } : {}), note: w.note.slice(0, 500) });
  return made.ok ? { versionId: made.row.id, version: made.row.version } : { error: made.error, status: made.status };
}

const writeTask = (brief: string) =>
  ["You are the Copywriter. Write the copy this brief asks for, in the language of the brief, ready to use as written.", 'Answer with one JSON object: {"text": "the copy"}.', "", "Brief:", brief].join("\n");

export async function flowRunDeps(d: Db, campaign: Campaign, actor: FlowActor, rules: BrandRule[], store: ConnectorStore = pgConnectorStore(d)): Promise<FlowRunDeps> {
  const deps = serviceDeps(d, bucket, actor.hub);
  const route = await routesOf(store);
  return {
    call: (v) =>
      governedCall(deps, {
        slot: v.slot,
        ...(v.target ? { target: v.target } : {}),
        spaceId: campaign.spaceId,
        hubProject: campaign.hubProject,
        campaignId: campaign.id,
        prompt: v.prompt,
        level: SPACE_LEVEL,
        request: v.request,
        inputAssetIds: v.inputAssetIds,
        login: actor.session.login,
        memberId: actor.memberId,
      }),
    rules,
    images: brandImageAsk(d, { spaceId: campaign.spaceId, spaceSlug: campaign.space, hubProject: campaign.hubProject }, actor.hub, actor.session.login, actor.memberId),
    write: async (v) => {
      const out = await askModel({
        hub: actor.hub,
        project: campaign.hubProject,
        spaceSlug: campaign.space,
        who: "copywriter",
        title: `Copywriter: ${v.title}`.slice(0, 120),
        task: writeTask(v.brief),
        input: { surface: "flow", slot: v.slot },
        check: (json) => {
          const text = (json as { text?: unknown } | null)?.text;
          return typeof text === "string" && text.trim() ? text.trim().slice(0, 4000) : null;
        },
      });
      if (out.ok) return { status: "ok", text: out.value, taskId: out.by.taskId };
      return out.by.reason === "blocked" ? { status: "blocked" } : { status: "unavailable", reason: out.by.detail ?? out.by.reason };
    },
    compose: async (v) => {
      const dark = v.background === "dark" || ((v.background ?? "auto") === "auto" && v.base?.kind !== "asset" && isDarkTone(TONE_STAND_IN));
      const logoAssetId = dark && v.whiteLogoAssetId ? v.whiteLogoAssetId : v.logoAssetId;
      // An asset whose usage rights ran out enters no flow: not as the base, not as the lock's master.
      const inputs = [v.base?.kind === "asset" ? v.base.assetId : null, logoAssetId].filter((id): id is string => !!id);
      const unusable = inputs.length ? await unusableAssets(d, campaign.spaceId, inputs) : [];
      if (unusable.length) return { kind: "failed", error: unusable.map((u) => u.reason).join("; ") } satisfies Media;
      const base = v.base?.kind === "asset" ? await readAsset(d, campaign.spaceId, v.base.assetId) : null;
      const logo = logoAssetId ? await readAsset(d, campaign.spaceId, logoAssetId) : null;
      if (logoAssetId && !logo) return { kind: "failed", error: "the brand lock's master file could not be read" } satisfies Media;
      const svg = composeSvg({
        aspect: v.aspect,
        base: base ?? { tone: TONE_STAND_IN, label: v.title },
        logo,
        copy: v.copy,
        placement: v.placement,
        ...(v.logoSize != null ? { logoSize: v.logoSize } : {}),
        ...(v.logoMargin != null ? { logoMargin: v.logoMargin } : {}),
      });
      const [id] = await deps.ingest([{ kind: "bytes", bytes: new TextEncoder().encode(svg), contentType: "image/svg+xml" }], { spaceId: campaign.spaceId, memberId: actor.memberId, name: "flow-compose" });
      return { kind: "asset", assetId: id! };
    },
    output: (w) => writeOutput(d, campaign, actor, w),
    settled: (ids) => settledJobs(d, campaign.spaceId, ids),
    route,
    campaignId: campaign.id,
  };
}

/** The deliverable versions and cuts the flow's outputs wrote, newest first, each with the run that made it. */
export function versionsOf(graph: FlowGraph, runs: { id: string; createdAt: Date | string; by: string; revision: number; nodes: unknown }[]) {
  const out: { runId: string; at: string; by: string; revision: number; nodeId: string; title: string; format: string; versionId: string | null; version: number | null; cutId: string | null; message: string | null }[] = [];
  for (const run of runs) {
    for (const [nodeId, r] of Object.entries(run.nodes as NodeResults)) {
      const node = graph.nodes.find((n) => n.id === nodeId);
      if (!node || node.kind !== "output" || r.reused || (!r.versionId && !r.cutId)) continue;
      out.push({ runId: run.id, at: new Date(run.createdAt).toISOString(), by: run.by, revision: run.revision, nodeId, title: node.title, format: node.config.format ?? "social", versionId: r.versionId ?? null, version: r.version ?? null, cutId: r.cutId ?? null, message: r.message ?? null });
    }
  }
  return out;
}

/** One run of the flow as it is now, kept as a row of the run history with each node's result. */
export async function runOnce(d: Db, campaign: Campaign, flow: FlowRow, actor: FlowActor, thread: ThreadStore<unknown, unknown> | null, t: Translate): Promise<{ runId: string; outcome: RunOutcome }> {
  const rules = await spaceRules(d, campaign.spaceId);
  const deps = await flowRunDeps(d, campaign, actor, rules);
  const runId = await startRun(d, flow, actor.memberId);
  const prev = await lastResults(d, flow.id);
  let outcome: RunOutcome;
  try {
    outcome = await runFlow(readGraph(flow.graph), prev.nodes, deps);
  } catch (e) {
    await failRun(d, runId, prev.nodes);
    throw e;
  }
  await finishRun(d, runId, outcome);
  if (thread) await postExchange(thread, runExchange(readGraph(flow.graph), outcome, t, actor.session.login), Date.now(), FLOW_PREFIX);
  return { runId, outcome };
}

const TONE: Record<string, ToolLine["tone"]> = { done: "ok", sandbox: "ok", pass: "ok", warn: "warn", pending: "warn", waiting: "warn", blocked: "bad", refused: "bad", failed: "bad", stopped: "bad" };

/** The run as the thread tells it: Lead's summary, a tool line per node the run made, Brand Guardian's word on a block. */
function runExchange(g: FlowGraph, out: RunOutcome, t: Translate, login: string) {
  const lines: ToolLine[] = out.made.slice(0, 30).map((id) => {
    const n = g.nodes.find((x) => x.id === id)!;
    const r = out.nodes[id]!;
    const agent: ToolLine["agent"] = n.kind === "check" || n.kind === "rule" || n.kind === "lock" ? "brand" : n.kind === "image" || n.kind === "compose" ? "visual" : "producer";
    return { agent, tool: `${r.connector ?? "flow"}.${n.kind}`, summary: n.title, result: `${r.status}${r.costUsd ? `, ${r.costUsd.toFixed(3)} USD` : ""}${r.message ? `: ${r.message.slice(0, 160)}` : ""}`, tone: TONE[r.status] ?? "ok" };
  });
  const blocked = g.nodes.find((n) => n.kind === "check" && out.nodes[n.id]?.status === "blocked");
  const reply =
    out.status === "blocked" && blocked
      ? t("flow.run.blocked", { title: blocked.title, why: out.nodes[blocked.id]?.message ?? "" })
      : t(out.status === "pending" ? "flow.run.pending" : out.status === "failed" ? "flow.run.failed" : out.status === "blocked" ? "flow.run.refused" : "flow.run.done", {
          made: out.made.length,
          kept: Object.keys(out.nodes).length - out.made.length,
          cost: out.costUsd.toFixed(3),
        });
  return { user: { name: login, text: t("flow.run.asked") }, agent: out.status === "blocked" && blocked ? "brand" : "lead", reply, lines };
}

/** The crew's proposals on the person's message, kept open on the flow and written to the thread. */
export async function askFlowCrew(d: Db, campaign: Campaign, flow: FlowRow, actor: FlowActor, thread: ThreadStore<unknown, unknown> | null, text: string, t: Translate): Promise<{ proposals: string[]; answeredBy: AnsweredBy }> {
  const rules = await spaceRules(d, campaign.spaceId);
  const user = { name: actor.session.login, text: text.slice(0, 4000) };
  // The person's message and Lead's "asking the model" go to the thread as soon as the task run starts: the run takes
  // some tens of seconds, and the thread's stream shows the crew at work meanwhile.
  let asked = false;
  const { proposals: said, by } = await proposeFlow(
    text,
    { graph: readGraph(flow.graph), rules, t, newId: () => crypto.randomUUID().slice(0, 8) },
    {
      hub: actor.hub,
      project: campaign.hubProject,
      spaceSlug: campaign.space,
      input: { campaign: campaign.id, flow: flow.id },
      onStart: async (task) => {
        if (!thread) return;
        asked = true;
        await postExchange(thread, { user, agent: "lead", reply: t("answer.asking", { task }), lines: [] }, Date.now(), FLOW_PREFIX);
      },
    },
  );
  const ids = await addProposals(d, flow.id, actor.memberId, said);
  if (thread) {
    const first = asked ? null : user;
    const line = answerLine(by, t);
    if (!said.length) await postExchange(thread, { user: first, agent: "lead", reply: t("flow.propose.none"), lines: [{ agent: "lead", ...line }] }, Date.now(), FLOW_PREFIX);
    for (const [i, p] of said.entries()) await postExchange(thread, { user: i === 0 ? first : null, agent: p.agent, reply: p.message, lines: i === 0 ? [{ agent: "lead", ...line }] : [] }, Date.now(), FLOW_PREFIX);
  }
  return { proposals: ids, answeredBy: by };
}

export interface NodeModelView {
  connector: string | null;
  model: string | null;
  mode: "sandbox" | "live" | "refused";
  reason: string | null;
}

/** What the Flow screen reads in one request. The jobs and image checks that settled since the last run are written
 * back on it, so a finished video shows without running again. */
export async function flowView(d: Db, campaign: Campaign, actor: FlowActor, store: ConnectorStore = pgConnectorStore(d)) {
  const flow = await ensureFlow(d, campaign, actor.memberId);
  const graph = readGraph(flow.graph);
  const rules = await spaceRules(d, campaign.spaceId);
  const last = await lastResults(d, flow.id);
  let results: NodeResults = last.nodes;
  if (last.runId && Object.values(results).some((r) => r.status === "pending")) {
    const images = brandImageAsk(d, { spaceId: campaign.spaceId, spaceSlug: campaign.space, hubProject: campaign.hubProject }, actor.hub, actor.session.login, actor.memberId);
    const settled = await settleResults(results, { rules, images, settled: (ids) => settledJobs(d, campaign.spaceId, ids) });
    if (JSON.stringify(settled) !== JSON.stringify(results)) {
      results = settled;
      await keepResults(d, last.runId, results, statusOf(results));
    }
  }
  const route = await routesOf(store);
  const now = new Date();
  const models: Record<string, NodeModelView> = {};
  const estimates: Record<string, number> = {};
  for (const n of graph.nodes) {
    estimates[n.id] = nodeEstimate(n, route);
    if (!isModelKind(n.kind)) continue;
    const target = targetOf(n, route);
    if (!target) {
      models[n.id] = { connector: null, model: null, mode: "refused", reason: "no model on the route" };
      continue;
    }
    const v = await verdictFor(store, target, { spaceId: campaign.spaceId, level: SPACE_LEVEL, prompt: "" }, await store.route(SLOT_OF[n.kind]), now);
    models[n.id] = { ...target, mode: v.ok ? v.mode : "refused", reason: v.ok ? null : v.message };
  }
  const hashes = Object.fromEntries(Object.entries(results).map(([id, r]) => [id, r.hash]));
  const stale = [...staleNodes(graph, new Map(Object.entries(hashes)), ruleSignature(rules))];
  const runs = await runsOf(d, flow.id);
  const proposals = await openProposals(d, flow.id);
  const thread = await threadOf(d, campaign.id);
  const chat = thread ? videoChat((await snapshotOf(d, thread.id)).messages, 120, FLOW_PREFIX) : [];

  // Short-lived links to the images the canvas shows: the results' assets and the locks' masters.
  const ids = new Set<string>();
  for (const r of Object.values(results)) {
    if (r.media?.kind === "asset") ids.add(r.media.assetId);
    for (const s of r.stills ?? []) if (s.kind === "asset") ids.add(s.assetId);
  }
  for (const r of rules) if (r.kind === "lock") for (const a of r.assetIds.slice(0, 1)) ids.add(a);
  const urls: Record<string, { url: string; contentType: string; name: string }> = {};
  if (ids.size) {
    const rows = await d
      .select({ id: assets.id, key: assets.objectKey, contentType: assets.contentType, name: assets.name })
      .from(assets)
      .where(and(inArray(assets.id, [...ids].slice(0, 200)), eq(assets.spaceId, campaign.spaceId), eq(assets.status, "ready")));
    for (const a of rows) urls[a.id] = { url: await presignDownload(await bucket(), a.key, 900), contentType: a.contentType, name: a.name };
  }
  const choices = Object.fromEntries(MODEL_KINDS.map((k) => [k, modelChoices(k)])) as Record<ModelKind, ModelChoice[]>;
  const routeOf = Object.fromEntries(MODEL_KINDS.map((k) => [k, route(SLOT_OF[k])]));

  return {
    campaign: { id: campaign.id, title: campaign.title, space: campaign.space, hubProject: !!campaign.hubProject },
    flow: { id: flow.id, revision: flow.revision, graph },
    results,
    stale,
    estimates,
    estimateUsd: flowEstimate(graph, route),
    staleEstimateUsd: flowEstimate(graph, route, new Set(stale)),
    models,
    choices,
    routes: routeOf,
    rules: rules.map((r) => ({ id: r.id, kind: r.kind, subtype: r.subtype, title: r.title, text: r.text, onViolation: r.onViolation, status: r.status, scope: r.scope, checks: r.checks.map((c) => ({ kind: c.kind, label: c.label })), assetIds: r.assetIds })),
    runs: runs.map(({ nodes, made, ...r }) => ({ ...r, made: made.length, nodes: Object.fromEntries(Object.entries(nodes as unknown as NodeResults).map(([id, x]) => [id, { status: x.status, costUsd: x.costUsd, reused: !!x.reused }])) })),
    proposals: proposals.map((p) => ({
      ...p,
      estimateUsd: flowEstimate({ nodes: p.ops.add.nodes, edges: [] }, route),
      estimates: Object.fromEntries(p.ops.add.nodes.map((n) => [n.id, nodeEstimate(n, route)])) as Record<string, number>,
    })),
    versions: versionsOf(graph, runs),
    chat,
    urls,
  };
}

export type FlowView = Awaited<ReturnType<typeof flowView>>;
