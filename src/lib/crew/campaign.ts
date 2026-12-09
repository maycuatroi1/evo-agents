import path from "node:path";
import { asc, eq } from "drizzle-orm";
import type { Db } from "@/db/client";
import { campaigns, creativeSteps, skills, spaces } from "@/db/schema";
import { claimSync, ensureThread, pgThreadStore } from "../agui/store";
import { loadBrain } from "../brain/store";
import { designBriefFromAnswer, isDirectionTask, keyMessageFromAnswer } from "../create/direction";
import { designBriefText, directionText, saveCrewDesignBrief, saveCrewKeyMessage } from "../create/direction-store";
import { CREATE_STEPS, type FormatKey } from "../create/flow";
import { IMC_SOP, IMC_TASKS, assembleImcPlan } from "../create/imc";
import { angleState, angleTotal, saveImcPlan, type Campaign } from "../create/store";
import type { HubCall } from "../dlp";
import { loadPreset } from "../presets/loader";
import { reviewOf } from "../review/store";
import { skillsByRole } from "../skills/model";
import { crewOf, curatorOf, type CrewMember, type HubAgent } from "./profiles";
import type { CrewPreset } from "./roles";
import { HUB_CONNECTOR } from "../budgets/model";
import { pgBudgetGate, recordHubRun } from "../budgets/store";
import { emitInto } from "../connectors/jobs";
import { promptKnowledgeOf } from "../knowledge/store";
import { CrewRuntime, initialCrewInternal, initialCrewState, type CampaignFacts, type CrewBudget, type CrewDeps, type CrewInternal, type CrewState } from "./runtime";

// The crew runtime of one campaign, wired to the app: its thread on Postgres, the campaign's facts from the
// workspace's tables, and the hub as the signed-in person.

const presets = new Map<string, Promise<CrewPreset | null>>();

/** The crew preset of the space's preset, read once per process; none when the preset is not on this machine. */
function crewPreset(presetId: string | null): Promise<CrewPreset | null> {
  if (!presetId || !/^[a-z0-9][a-z0-9-]{0,59}$/.test(presetId)) return Promise.resolve(null);
  let p = presets.get(presetId);
  if (!p) {
    p = loadPreset(path.resolve("presets", presetId))
      .then((x) => x.crew)
      .catch(() => null);
    presets.set(presetId, p);
  }
  return p;
}

export async function crewOfSpace(
  db: Db,
  spaceId: string,
): Promise<{ crew: CrewMember[]; capUsd: number | null; space: { id: string; slug: string; name: string } }> {
  const [space] = await db.select({ id: spaces.id, slug: spaces.slug, name: spaces.name, presetId: spaces.presetId }).from(spaces).where(eq(spaces.id, spaceId));
  if (!space) throw new Error(`no space ${spaceId}`);
  const preset = await crewPreset(space.presetId);
  const assigned = await db.select({ name: skills.name, status: skills.status, liveVersionId: skills.liveVersionId, agents: skills.agents }).from(skills).where(eq(skills.spaceId, spaceId));
  return { crew: crewOf(space, preset ?? undefined, skillsByRole(assigned)), capUsd: preset?.runCapUsd ?? null, space };
}

/** The profiles `pnpm crew:sync` writes for a space: its six crew members and the Curator, from the space's preset and
 * the skills assigned to it. */
export async function hubProfilesOfSpace(db: Db, spaceId: string): Promise<HubAgent[]> {
  const { crew, space } = await crewOfSpace(db, spaceId);
  const [row] = await db.select({ presetId: spaces.presetId }).from(spaces).where(eq(spaces.id, spaceId));
  const preset = await crewPreset(row?.presetId ?? null);
  return [...crew, curatorOf(space, preset ?? undefined)];
}

/** The brief the prompts carry: the first steps of the C.R.E.A.T.E flow, as text. */
export async function briefOf(db: Db, campaign: Campaign): Promise<string> {
  const rows = await db
    .select({ step: creativeSteps.step, payload: creativeSteps.payload })
    .from(creativeSteps)
    .where(eq(creativeSteps.campaignId, campaign.id))
    .orderBy(asc(creativeSteps.step));
  const parts = [`SOP: ${campaign.sop}`];
  for (const s of CREATE_STEPS) {
    const row = rows.find((r) => r.step === s.key);
    if (!row) continue;
    // The IMC plan the crew made is in the Research step, but each task reads its own sources, not the plan again.
    const text = Object.entries(row.payload)
      .filter(([k]) => k !== "imcPlan")
      .map(([k, v]) => (typeof v === "string" ? (v.trim() ? `${k}: ${v.trim()}` : "") : v && typeof v === "object" ? `${k}: ${JSON.stringify(v)}` : ""))
      .filter(Boolean)
      .join("\n");
    if (text) parts.push(`### ${s.label}\n${text}`);
  }
  // The key message and the channels of the IMC plan, for every task after them.
  const direction = await directionText(db, campaign.id);
  if (direction) parts.push(`### Direction\n${direction}`);
  return parts.join("\n\n");
}

export function campaignFacts(db: Db, campaign: Campaign, hub: HubCall): CampaignFacts {
  return {
    angleTotal: () => angleTotal(db, campaign.id),
    angleApproved: async () => (await angleState(db, campaign.id)).approved,
    brief: () => briefOf(db, campaign),
    designBrief: (format) => designBriefText(db, campaign.id, format as FormatKey),
    brain: async () => {
      const [space] = await db.select({ id: spaces.id, name: spaces.name }).from(spaces).where(eq(spaces.id, campaign.spaceId));
      return loadBrain(db, space!);
    },
    gates: async () => (await reviewOf(db, campaign, hub, { inspect: true })).gates,
    knowledge: () => promptKnowledgeOf(db, campaign.spaceId),
  };
}

/** The budgets the campaign's crew counts against: its hub runs are the "hub" connector's, each agent's by its handle. */
export function crewBudget(db: Db, campaign: Campaign): CrewBudget {
  const gate = pgBudgetGate(db, emitInto(db));
  const scope = (agent: string | null, login: string | null) => ({ spaceId: campaign.spaceId, campaignId: campaign.id, login, connector: HUB_CONNECTOR, agent });
  return {
    check: async (by) => {
      const v = await gate.check(scope(by.agent, by.login), 0);
      return v.ok ? v : { ok: false, message: v.message };
    },
    record: async (run) => {
      await recordHubRun(db, { project: campaign.hubProject ?? "", runId: run.runId, spaceId: campaign.spaceId, campaignId: campaign.id, agent: run.agent, title: run.title, login: run.login, costUsd: run.costUsd });
      await gate.spent(scope(run.agent, run.login));
    },
  };
}

/** The hook of an IMC plan campaign: each answer of the plan's tasks assembles the plan again, into the Research step. */
export function imcPlanHook(db: Db, campaign: Campaign): CrewDeps["onTaskDone"] {
  if (campaign.sop !== IMC_SOP) return undefined;
  return async (state, key) => {
    if (!(IMC_TASKS as readonly string[]).includes(key)) return;
    const outputs = Object.fromEntries(IMC_TASKS.map((k) => [k, state.tasks[k]?.status === "done" ? state.tasks[k]!.output : null]));
    await saveImcPlan(db, campaign.id, assembleImcPlan(outputs));
  };
}

/** The key message and the design briefs the crew wrote, saved as versions of the campaign when their task is done:
 * the same documents a person edits and pins. The key message carries the channels of the IMC plan when it has one. */
export function directionHook(db: Db, campaign: Campaign): CrewDeps["onTaskDone"] {
  return async (state, key) => {
    const task = state.tasks[key];
    if (!isDirectionTask(key) || task?.status !== "done" || !task.output) return;
    const [row] = await db.select({ by: campaigns.createdBy }).from(campaigns).where(eq(campaigns.id, campaign.id));
    if (!row) return;
    if (key === "key-message") {
      const km = keyMessageFromAnswer(task.output);
      if (km) await saveCrewKeyMessage(db, campaign.id, row.by, km);
      return;
    }
    const format = key.slice("design-brief-".length) as FormatKey;
    const brief = designBriefFromAnswer(task.output, format);
    if (brief) await saveCrewDesignBrief(db, campaign.id, row.by, brief);
  };
}

/** The hooks of a campaign's crew, one after the other. */
function hooksOf(...hooks: CrewDeps["onTaskDone"][]): CrewDeps["onTaskDone"] {
  const live = hooks.filter((h) => h !== undefined);
  if (live.length === 0) return undefined;
  return async (state, key) => {
    for (const h of live) await h(state, key);
  };
}

/** The campaign's thread, made on first use, and its runtime as the caller. */
export async function crewRuntimeFor(db: Db, campaign: Campaign, hub: HubCall) {
  const { crew, capUsd } = await crewOfSpace(db, campaign.spaceId);
  const thread = await ensureThread(
    db,
    { id: campaign.id, spaceId: campaign.spaceId },
    () => initialCrewState({ id: campaign.id, title: campaign.title, sop: campaign.sop }, crew),
    initialCrewInternal,
  );
  const store = pgThreadStore<CrewState, CrewInternal>(db, thread.id);
  const runtime = new CrewRuntime({ store, hub, project: campaign.hubProject ?? "", crew, capUsd, budget: crewBudget(db, campaign), facts: campaignFacts(db, campaign, hub), onTaskDone: hooksOf(imcPlanHook(db, campaign), directionHook(db, campaign)) });
  return { threadId: thread.id, runtime, store };
}

/** One look at the hub's runs of the thread, by whichever viewer's replica claims it first. */
export async function syncIfDue(db: Db, threadId: string, runtime: CrewRuntime): Promise<void> {
  if (await claimSync(db, threadId)) await runtime.sync();
}
