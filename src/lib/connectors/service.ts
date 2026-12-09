import { EventType, type AGUIEvent } from "@ag-ui/core";
import { inspectText, type HubCall, type Inspection } from "../dlp";
import type { Adapter, Credentials, GenerateRequest, Http, Output } from "./adapters/types";
import { gate, withPlatformApproval, type Approval, type GateResult, type Governance, type Refusal } from "./governance";
import { targetKey, type Skip } from "./routing";
import { sandboxResult } from "./sandbox";
import { lockedAssetHit, type LockedAsset } from "../rules/model";
import { redactPrompt, type Provenance } from "../assets/rights";
import { assetIdInKey } from "../dam/s3";
import type { BudgetGate } from "../budgets/store";
import { adapterConnector, connectorById, estimateUsd, highestLevel, levelAtMost, type DataLevel, type Route, type RouteTarget } from "./registry";

// The one way an agent, a test call or the composer calls an outside image, video or voice model. In order: the
// project's DLP policy inspects the prompt (a block stops here, and nothing leaves without an inspection); the route
// gives the primary and the fallback; the gate decides for each whether it may be called and how (live with a key,
// sandbox without one); a refusal or a provider error moves to the fallback and says why in the campaign thread's
// AG-UI stream; a long job is queued and followed in the background. Every attempt is recorded with its DLP result,
// never with a key.

export interface CallRecord {
  connector: string;
  model: string;
  slot: string | null;
  spaceId: string;
  campaignId: string | null;
  status: "ok" | "sandbox" | "pending" | "blocked" | "refused" | "error";
  mode: "live" | "sandbox" | null;
  dlpMode: string | null;
  dlpFindings: { kind: string; count: number }[];
  excerpt: string | null;
  costUsd: number;
  durationMs: number | null;
  reason: Refusal | "dlp_block" | "locked_asset" | "rights_expired" | "rights_not_allowed" | null;
  message: string | null;
  fallbackFrom: string | null;
  assetIds: string[];
  createdBy: string;
  /** Whose key a live call went out with; the organization's when left out. */
  source?: KeySource;
}

/** Whose key a call goes out with: the organization's own, or the platform's. */
export type KeySource = "org" | "platform";

/** The platform's key for a connector of an organization that has no key of its own for it and has the platform's
 * keys on: the platform's approval it carries, and what the organization's calls with platform keys may spend this
 * month and spent. */
export interface PlatformKey {
  approval: Approval;
  capUsd: number;
  spentUsd: number;
}

export interface JobInput {
  callId: string;
  connector: string;
  model: string;
  request: GenerateRequest;
  handle: string;
  progress: number | null;
  spaceId: string;
  campaignId: string | null;
  memberId: string;
  /** What a fallback after the job fails needs: the route's task and the call's data level. */
  slot: string | null;
  level: DataLevel;
  login: string;
  inspection: Inspection;
  /** What the assets the job makes record of how they were made. */
  provenance?: Provenance;
  /** Whose key submitted the job, and so polls it. */
  source?: KeySource;
}

export interface ConnectorStore {
  governance(connector: string): Promise<Governance>;
  hasKey(connector: string): Promise<boolean>;
  /** The opened credential, the organization's or with `source` "platform" the platform's: only for the adapter's call,
   * never returned or logged. */
  credentials(connector: string, source?: KeySource): Promise<Credentials | null>;
  /** Whether the connector is on for the space; `unset` when no admin switched it either way. */
  spaceEnabled(connector: string, spaceId: string, unset?: boolean): Promise<boolean>;
  /** The platform's key the connector may call with; none in a store without the platform's keys. */
  platformKey?(connector: string): Promise<PlatformKey | null>;
  route(slot: string): Promise<Route>;
  /** USD recorded this calendar month (UTC) by the connector, and by the route's task. */
  connectorSpent(connector: string): Promise<number>;
  slotSpent(slot: string): Promise<number>;
  record(call: CallRecord): Promise<string>;
  /** Queue a long job; the URL the provider may call back carries a token whose hash only is kept. */
  enqueue(job: JobInput, webhook: boolean): Promise<{ jobId: string; webhookUrl: string | null }>;
  /** Give a submitted job its provider handle: only a job still queued, a job's state never goes back. */
  started(jobId: string, handle: string, progress: number | null): Promise<void>;
  /** End a long call and its job: what it cost, what it made, or why it failed. Only a job not ended yet and, with
   * `lease`, only while that claim still holds it; false when the job was not this caller's to end. */
  settle(callId: string, jobId: string, end: Pick<CallRecord, "status" | "costUsd" | "durationMs" | "reason" | "message"> & { assetIds?: string[] }, lease?: string | null): Promise<boolean>;
}

export interface ServiceDeps {
  store: ConnectorStore;
  /** The hub as the signed-in person: the DLP inspection. */
  hub: HubCall | null;
  http: Http;
  adapters: Record<string, Adapter>;
  /** Put the outputs in the media bucket as assets of the space; their ids. */
  ingest(outputs: Output[], into: { spaceId: string; memberId: string; name: string; provenance?: Provenance }): Promise<string[]>;
  /** Append AG-UI events to the campaign's thread; none without a campaign. */
  emit(campaignId: string, events: AGUIEvent[]): Promise<void>;
  /** The assets the space's active brand locks keep: none of them leaves in a call. */
  lockedAssets?(spaceId: string): Promise<LockedAsset[]>;
  /** The input assets the call may not use: their rights ran out, do not cover the call's channel or region, or are
   * not set where the space blocks unlicensed assets. None of them enters a flow. */
  unusableAssets?(spaceId: string, ids: string[], use?: { channel?: string | null; region?: string | null }): Promise<{ id: string; name: string; reason: string; code?: string }[]>;
  /** The budgets every live call asks first, the connector's and the route's caps among them as two of their levels;
   * without it the gate holds those two caps alone. */
  budgets?: BudgetGate;
  now?: () => Date;
}

export interface CallInput {
  /** A route's task, or a target of its own (an admin's test call); both, a model picked for the route's task. */
  slot?: string;
  target?: RouteTarget;
  spaceId: string;
  hubProject: string | null;
  campaignId?: string | null;
  prompt: string;
  /** The data level the prompt carries, the route's ceiling holds it; the DLP findings can only raise it. */
  level: DataLevel;
  request?: Omit<GenerateRequest, "model" | "prompt" | "webhookUrl">;
  /** The space's assets the call takes as inputs: a locked one refuses the call. */
  inputAssetIds?: string[];
  /** Where what the call makes goes out: an input asset whose rights do not cover the channel or region refuses it. */
  channel?: string | null;
  region?: string | null;
  /** The Flow canvas's flow and node the call runs for, kept in the provenance of what it makes. */
  origin?: { flow?: { id: string; name: string } | null; node?: { id: string; label: string } | null };
  login: string;
  memberId: string;
  /** For a fallback after a long job failed: the inspection the call already had, and the attempt that failed. */
  inspected?: Inspection;
  failed?: Skip;
  /** A check answered in words, not a file: the call goes to the hub, as `ask` starts it with the inspected prompt. */
  ask?: HubAsk;
}

/** Start a check that a language model answers in words, as a task run of the space's hub project (Brand Guardian
 * reading a version's image): the route's language model when it names one, else the agent's own. The id of the run
 * comes back, to read its answer later; nothing comes back as a file, so nothing is ingested. */
export type HubAsk = (cleared: string, target: RouteTarget | null) => Promise<{ handle: string } | { error: string }>;

/** How the call log names a hub check whose route names no language model: the agent's own on the hub. */
export const HUB_AGENT_TARGET: RouteTarget = { connector: "hub", model: "agent" };

export type CallResult =
  | { status: "blocked"; inspection: Inspection; callId: string | null }
  | { status: "refused"; inspection: Inspection | null; skipped: Skip[]; callId: string | null; message: string }
  | {
      status: "ok" | "sandbox" | "pending";
      callId: string;
      jobId: string | null;
      target: RouteTarget;
      mode: "live" | "sandbox";
      inspection: Inspection;
      assetIds: string[];
      text: string | null;
      url: string | null;
      costUsd: number;
      fallbackFrom: Skip | null;
      skipped: Skip[];
    };

const excerptOf = (text: string) => text.replace(/\s+/g, " ").trim().slice(0, 160);

export { estimateUsd };

export function fallbackEvent(slot: string | null, from: Skip, to: RouteTarget | null, now: number): AGUIEvent {
  return {
    type: EventType.CUSTOM,
    name: "evo.connector_fallback",
    value: { slot, from: targetKey(from.target), to: to ? targetKey(to) : null, reason: from.reason, message: from.message },
    timestamp: now,
  } as AGUIEvent;
}

export function progressEvent(value: { job: string; connector: string; model: string; status: string; progress: number | null; assets?: string[]; error?: string }, now: number): AGUIEvent {
  return { type: EventType.CUSTOM, name: "evo.connector_progress", value, timestamp: now } as AGUIEvent;
}

export type Verdict = GateResult & { source: KeySource };

/** May `target` be called for this input now, and how, and with whose key. With `capsAsBudgets` the caps are left to
 * the budgets, which count them as the connector and agent levels; the platform's cap of the organization holds
 * either way. */
export async function verdictFor(
  store: ConnectorStore,
  target: RouteTarget,
  i: { spaceId: string; level: DataLevel; prompt: string; durationS?: number },
  route: Route,
  now: Date,
  capsAsBudgets = false,
): Promise<Verdict> {
  const c = connectorById(target.connector);
  if (!c) return { ok: false, reason: "no_route", message: `no connector ${target.connector}`, source: "org" };
  if (c.route !== "adapter" || !c.models.some((m) => m.id === target.model)) {
    return { ok: false, reason: "no_route", message: `${c.name} has no model ${target.model} here`, source: "org" };
  }
  const [governance, hasKey, connectorSpentUsd, agentSpentUsd] = await Promise.all([
    store.governance(c.id),
    store.hasKey(c.id),
    store.connectorSpent(c.id),
    route.monthlyCapUsd !== null ? store.slotSpent(route.slot) : Promise.resolve(0),
  ]);
  const platform = !hasKey && store.platformKey ? await store.platformKey(c.id) : null;
  // A connector the platform's key serves is on in a space until an admin switches it off there.
  const spaceEnabled = await store.spaceEnabled(c.id, i.spaceId, !!platform);
  const estimate = estimateUsd(target, i);
  const ruled = platform ? withPlatformApproval(governance, platform.approval) : governance;
  const verdict = gate({
    connector: c,
    governance: capsAsBudgets ? { ...ruled, monthlyCapUsd: null } : ruled,
    hasKey: hasKey || !!platform,
    spaceEnabled,
    level: i.level,
    maxLevel: route.maxLevel,
    connectorSpentUsd,
    agentSpentUsd,
    agentCapUsd: capsAsBudgets ? null : route.monthlyCapUsd,
    estimateUsd: estimate,
    now,
  });
  if (!platform) return { ...verdict, source: "org" };
  if (verdict.ok && platform.spentUsd + estimate > platform.capUsd) {
    return { ok: false, reason: "platform_cap", message: `the platform's keys would pass this organization's monthly cap of ${platform.capUsd} USD`, source: "platform" };
  }
  return { ...verdict, source: "platform" };
}

/** The level a call is gated at: the caller's, raised to `customer` when the DLP policy found customer data and let
 * it leave unmasked (mode off). A redacted text left masked, so its findings do not raise it. */
export function levelOf(declared: DataLevel, inspection: Inspection): DataLevel {
  const unmasked = inspection.mode !== "redact" && inspection.findings.some((f) => f.count > 0);
  return unmasked ? highestLevel(declared, "customer") : declared;
}

export async function governedCall(deps: ServiceDeps, input: CallInput): Promise<CallResult> {
  const now = deps.now ?? (() => new Date());
  const { store } = deps;
  // A slot with a target of its own is a model the person picked for that task: the route's ceiling and cap hold, the
  // route's models do not, and there is no fallback.
  const saved = input.slot ? await store.route(input.slot) : null;
  const route: Route = saved
    ? input.target
      ? { ...saved, primary: input.target, fallback: null }
      : saved
    : { slot: "test", primary: input.target ?? null, fallback: null, maxLevel: "secret", monthlyCapUsd: null };
  const firstTarget = route.primary ?? input.target ?? null;

  const base = (target: RouteTarget): Omit<CallRecord, "status" | "mode" | "costUsd" | "durationMs" | "reason" | "message" | "fallbackFrom" | "assetIds"> => ({
    connector: target.connector,
    model: target.model,
    slot: input.slot ?? null,
    spaceId: input.spaceId,
    campaignId: input.campaignId ?? null,
    dlpMode: inspection?.mode ?? null,
    dlpFindings: inspection?.findings ?? [],
    excerpt: inspection && !inspection.blocked ? excerptOf(inspection.text) : null,
    createdBy: input.login,
  });

  let inspection: Inspection | null = input.inspected ?? null;

  // 0. Brand locks: a prompt or an input that carries a locked asset never leaves.
  const lockedList = deps.lockedAssets ? await deps.lockedAssets(input.spaceId) : [];
  const locked = deps.lockedAssets ? lockedAssetHit(input.prompt, input.request, input.inputAssetIds, lockedList) : null;
  if (locked) {
    const message = `the call carries ${locked.name}, which the brand lock "${locked.ruleTitle}" keeps`;
    const callId = firstTarget
      ? await store.record({ ...base(firstTarget), status: "refused", mode: null, costUsd: 0, durationMs: null, reason: "locked_asset", message, fallbackFrom: null, assetIds: [] })
      : null;
    return { status: "refused", inspection: null, skipped: [], callId, message };
  }

  // 0b. Usage rights: an input asset whose rights ran out, or do not cover the call's channel or region, enters no flow.
  const inputs = [...(input.inputAssetIds ?? []), assetIdInKey(input.request?.imageUrl)].filter((id): id is string => !!id);
  const use = input.channel || input.region ? { channel: input.channel ?? null, region: input.region ?? null } : undefined;
  const unusable = deps.unusableAssets && inputs.length ? await (use ? deps.unusableAssets(input.spaceId, inputs, use) : deps.unusableAssets(input.spaceId, inputs)) : [];
  if (unusable.length) {
    const message = unusable.map((u) => u.reason).join("; ");
    const reason = unusable.every((u) => !u.code || u.code === "rights_expired") ? "rights_expired" : "rights_not_allowed";
    const callId = firstTarget
      ? await store.record({ ...base(firstTarget), status: "refused", mode: null, costUsd: 0, durationMs: null, reason, message, fallbackFrom: null, assetIds: [] })
      : null;
    return { status: "refused", inspection: null, skipped: [], callId, message };
  }

  // 1. DLP: nothing leaves without the project's inspection.
  if (!inspection) {
    if (!input.hubProject || !deps.hub) {
      return { status: "refused", inspection: null, skipped: [], callId: null, message: "this space has no hub project, so nothing can be inspected or sent" };
    }
    inspection = await inspectText(deps.hub, input.hubProject, input.prompt);
  }
  if (inspection.blocked) {
    const callId = firstTarget
      ? await store.record({ ...base(firstTarget), status: "blocked", mode: null, costUsd: 0, durationMs: null, reason: "dlp_block", message: "blocked by the DLP policy", fallbackFrom: null, assetIds: [] })
      : null;
    return { status: "blocked", inspection, callId };
  }
  const prompt = inspection.text;
  const extras = input.request ?? {};
  // The prompt the provenance keeps is the inspected one, redacted again: no locked name, address or long number.
  const locks = lockedList.map((a) => a.name);
  const provenanceOf = (target: RouteTarget, callId: string | null): Provenance => ({
    connector: target.connector,
    model: target.model,
    slot: input.slot ?? null,
    callId,
    campaignId: input.campaignId ?? null,
    flow: input.origin?.flow ?? null,
    node: input.origin?.node ?? null,
    prompt: redactPrompt(prompt, { locked: locks }),
  });
  const level = levelOf(input.level, inspection);

  // 2a. A check answered in words: a language model on the hub, under the route's data ceiling; an image or video
  // model of the route cannot answer one and is never called for it.
  if (input.ask) {
    const lang = [route.primary, route.fallback].find((t): t is RouteTarget => !!t && connectorById(t.connector)?.route === "hub") ?? null;
    const target = lang ?? HUB_AGENT_TARGET;
    const refuse = async (reason: Refusal, message: string) => {
      const callId = await store.record({ ...base(target), status: "refused", mode: null, costUsd: 0, durationMs: null, reason, message, fallbackFrom: null, assetIds: [] });
      return { status: "refused" as const, inspection, skipped: [{ target, reason, message }], callId, message };
    };
    if (!levelAtMost(level, route.maxLevel)) return refuse("level", `this route takes data up to ${route.maxLevel}, the call carries ${level}`);
    const started = await input.ask(prompt, lang);
    if ("error" in started) {
      await store.record({ ...base(target), status: "error", mode: "live", costUsd: 0, durationMs: null, reason: "error", message: started.error, fallbackFrom: null, assetIds: [] });
      return { status: "refused", inspection, skipped: [{ target, reason: "error", message: started.error }], callId: null, message: started.error };
    }
    const callId = await store.record({ ...base(target), status: "pending", mode: "live", costUsd: 0, durationMs: null, reason: null, message: null, fallbackFrom: null, assetIds: [] });
    return { status: "pending", callId, jobId: started.handle, target, mode: "live", inspection, assetIds: [], text: null, url: null, costUsd: 0, fallbackFrom: null, skipped: [] };
  }

  // 2. The route, primary then fallback, each through the gate; a provider error moves on too.
  const skipped: Skip[] = input.failed ? [input.failed] : [];
  const tried = new Set(input.failed ? [targetKey(input.failed.target)] : []);
  const targets = [route.primary, route.fallback].filter((t): t is RouteTarget => !!t && !tried.has(targetKey(t)));
  const ev = { spaceId: input.spaceId, level, prompt, durationS: extras.durationS };

  for (const target of targets) {
    const verdict = await verdictFor(store, target, ev, route, now(), !!deps.budgets);
    if (!verdict.ok) {
      skipped.push({ target, reason: verdict.reason, message: verdict.message });
      continue;
    }
    // A live call spends: the budgets that count it answer first, blocked or held for an overrun approval.
    const scope = { spaceId: input.spaceId, campaignId: input.campaignId ?? null, login: input.login, connector: target.connector, agent: input.slot ?? null };
    if (verdict.mode === "live" && deps.budgets) {
      const b = await deps.budgets.check(scope, estimateUsd(target, ev));
      if (!b.ok) {
        skipped.push({ target, reason: b.reason, message: b.message });
        continue;
      }
    }
    const fallbackFrom = skipped[0] ?? null;
    if (fallbackFrom && input.campaignId) await deps.emit(input.campaignId, [fallbackEvent(input.slot ?? null, fallbackFrom, target, now().getTime())]);
    const fromKey = fallbackFrom ? targetKey(fallbackFrom.target) : null;
    const c = adapterConnector(target.connector)!;
    const model = c.models.find((m) => m.id === target.model)!;

    if (verdict.mode === "sandbox") {
      const s = sandboxResult(c, target.model, prompt);
      const callId = await store.record({ ...base(target), status: "sandbox", mode: "sandbox", costUsd: 0, durationMs: 0, reason: null, message: null, fallbackFrom: fromKey, assetIds: [] });
      return { status: "sandbox", callId, jobId: null, target, mode: "sandbox", inspection, assetIds: [], text: s.text, url: s.url, costUsd: 0, fallbackFrom, skipped };
    }

    const source = verdict.source;
    const credentials = await store.credentials(c.id, source);
    if (!credentials) {
      skipped.push({ target, reason: "error", message: `${c.name}'s key does not open` });
      continue;
    }
    const adapter = deps.adapters[model.adapter];
    if (!adapter) {
      skipped.push({ target, reason: "no_route", message: `no adapter ${model.adapter}` });
      continue;
    }
    const req: GenerateRequest = { model: target.model, prompt, ...extras };
    const started = Date.now();
    let jobId: string | null = null;
    let callId: string | null = null;
    if (c.long) {
      // A long job: the call row and the job first, so the provider's callback has somewhere to land.
      callId = await store.record({ ...base(target), status: "pending", mode: "live", costUsd: estimateUsd(target, { prompt, durationS: extras.durationS }), durationMs: null, reason: null, message: null, fallbackFrom: fromKey, assetIds: [], source });
      const job = await store.enqueue(
        { callId, connector: c.id, model: target.model, request: req, handle: "", progress: 0, spaceId: input.spaceId, campaignId: input.campaignId ?? null, memberId: input.memberId, slot: input.slot ?? null, level, login: input.login, inspection, provenance: provenanceOf(target, callId), source },
        c.webhook && !!adapter.webhook,
      );
      jobId = job.jobId;
      if (job.webhookUrl) req.webhookUrl = job.webhookUrl;
    }
    const step = await adapter.submit(req, { credentials, http: deps.http, now: () => now().getTime() });
    if (step.state === "failed") {
      const failed = { status: "error" as const, costUsd: 0, durationMs: Date.now() - started, reason: "error" as const, message: step.error };
      if (callId && jobId) await store.settle(callId, jobId, failed);
      else await store.record({ ...base(target), ...failed, mode: "live", fallbackFrom: fromKey, assetIds: [], source });
      skipped.push({ target, reason: "error", message: step.error });
      continue;
    }
    if (step.state === "pending") {
      if (!jobId) {
        // A provider that went async where the registry expected an answer: follow it as a job all the same.
        callId = await store.record({ ...base(target), status: "pending", mode: "live", costUsd: estimateUsd(target, { prompt, durationS: extras.durationS }), durationMs: null, reason: null, message: null, fallbackFrom: fromKey, assetIds: [], source });
        jobId = (await store.enqueue({ callId, connector: c.id, model: target.model, request: req, handle: step.handle, progress: step.progress, spaceId: input.spaceId, campaignId: input.campaignId ?? null, memberId: input.memberId, slot: input.slot ?? null, level, login: input.login, inspection, provenance: provenanceOf(target, callId), source }, false)).jobId;
      }
      await store.started(jobId, step.handle, step.progress);
      if (input.campaignId) {
        await deps.emit(input.campaignId, [progressEvent({ job: jobId, connector: c.id, model: target.model, status: "running", progress: step.progress }, now().getTime())]);
      }
      await budgetsSpent(deps, scope);
      return { status: "pending", callId: callId!, jobId, target, mode: "live", inspection, assetIds: [], text: null, url: null, costUsd: 0, fallbackFrom, skipped };
    }
    const assetIds = await deps.ingest(step.outputs, { spaceId: input.spaceId, memberId: input.memberId, name: `${c.id}-${target.model}`, provenance: provenanceOf(target, callId) });
    const ok = { status: "ok" as const, costUsd: step.usage.costUsd, durationMs: Date.now() - started, reason: null, message: null };
    let doneId: string;
    if (callId && jobId) {
      // A long job the provider finished at once: its pending call and queued job end here, not left to count.
      await store.settle(callId, jobId, { ...ok, assetIds });
      doneId = callId;
    } else doneId = await store.record({ ...base(target), ...ok, mode: "live", fallbackFrom: fromKey, assetIds, source });
    await budgetsSpent(deps, scope);
    return { status: "ok", callId: doneId, jobId, target, mode: "live", inspection, assetIds, text: null, url: null, costUsd: step.usage.costUsd, fallbackFrom, skipped };
  }

  // 3. Nothing could be called: say why, once, on the first target.
  const message = skipped.length ? skipped.map((s) => s.message).join("; ") : "no model is routed for this task";
  const callId = firstTarget
    ? await store.record({ ...base(firstTarget), status: "refused", mode: null, costUsd: 0, durationMs: null, reason: skipped[skipped.length - 1]?.reason ?? "no_route", message, fallbackFrom: null, assetIds: [] })
    : null;
  if (input.campaignId && skipped[0]) await deps.emit(input.campaignId, [fallbackEvent(input.slot ?? null, skipped[skipped.length - 1]!, null, now().getTime())]);
  return { status: "refused", inspection, skipped, callId, message };
}

/** The thresholds a counted call made a budget reach; an alert that fails never fails the call it follows. */
async function budgetsSpent(deps: ServiceDeps, scope: Parameters<BudgetGate["spent"]>[0]): Promise<void> {
  try {
    await deps.budgets?.spent(scope);
  } catch (e) {
    console.error("budget alert", e);
  }
}
