import { EventType, type AGUIEvent, type Interrupt, type ResumeEntry } from "@ag-ui/core";
import type { Emitted, ThreadRecord, ThreadStore } from "../agui/store";
import { beginRun, endRun, freshTranslator, interrupt, isFinal, translate, type AcpEvent, type FinalRunState, type RunContext, type TranslatorState } from "../agui/translate";
import { checkBrain, type BannedTerm, type Standard } from "../brain/check";
import { MAX_SCORE, PASS_MARK } from "../create/flow";
import { dispatchInspected, inspectText, type HubCall } from "../dlp";
import type { Inspection } from "../dlp-kinds";
import { HubError } from "../hub";
import type { GateResult } from "../review/gates";
import { downstream, planCampaign, readyTasks, validatePlan, type PlanTask } from "./plan";
import { ceilingOf, type CrewMember } from "./profiles";
import type { CrewRole } from "./roles";

// The crew of a campaign as one AG-UI thread. A crew execution is a run of the thread (RUN_STARTED to RUN_FINISHED or
// RUN_ERROR); each task of the Lead's plan is a step; each hub task run an agent makes for a task is a subagent, whose
// ACP events come in translated (../agui/translate). The checks the app makes itself, the brand brain, the DLP
// inspection of each prompt, the 28/35 angle gate and the seven approval gates, are tool calls of the run, and what
// needs a person (an angle under the mark, a prompt the DLP policy blocks, the final approval) ends the run with an
// interrupt the next run's `resume` answers.
//
// Everything the runtime knows is the thread's state (what a client sees, through STATE_SNAPSHOT and STATE_DELTA) and
// its internal record (the hub runs it follows: cursor and translator state). Every change happens in
// `store.write`, under the thread's lock, and every hub call happens outside it; a task is claimed before its
// dispatch, so two replicas never dispatch it twice.

export type CrewStatus = "idle" | "running" | "waiting" | "stopped" | "failed" | "done";
export type TaskStatus = "pending" | "dispatching" | "running" | "done" | "failed" | "blocked" | "stopped";
export type BlockReason = "angle_gate" | "dlp_block" | "confirm_spend";

export type TaskState = PlanTask & {
  status: TaskStatus;
  /** How many times it was dispatched. */
  attempts: number;
  hubTaskId: string | null;
  hubRunId: number | null;
  output: string | null;
  costUsd: number;
  durationMs: number;
  blocked: { reason: BlockReason; message: string } | null;
  error: string | null;
  /** The brand brain's check of its output. */
  brain: { passed: boolean; banned: string[]; failed: string[] } | null;
  /** A person confirmed its next model call while the crew asks first; its dispatch uses the confirmation up. */
  confirmed?: boolean;
};

export type AgentState = {
  role: CrewRole;
  handle: string;
  name: string;
  ceiling: Record<string, string[] | "all">;
  runs: number[];
  costUsd: number;
  durationMs: number;
  inputTokens: number;
  outputTokens: number;
  /** The tool calls of its ended runs, as the hub's trace counts them (GET .../runs/{id}/tool-stats). */
  tools?: Record<string, { calls: number; errors: number }>;
  /** The runs whose trace is in `tools`. */
  traced?: number[];
};

/** A message a person left for one agent of the crew: handed to its hub run when one can take it, otherwise added to
 * the prompt of its next task. */
export type CrewNote = { id: string; to: CrewRole; from: string; text: string; at: number; delivered: "live" | "prompt" | null };

export type CrewState = {
  campaign: { id: string; title: string; sop: string };
  crew: {
    status: CrewStatus;
    runId: string | null;
    runs: number;
    /** The most the crew may spend on the campaign, in USD, over all its runs and resumes; null: no cap. */
    capUsd?: number | null;
    /** What the crew spent on the campaign so far, over all its runs and resumes: each hub run's spend as the hub's
     * ledger keeps it while the run goes on (else the cost its usage events reported), then its final figure. */
    spentUsd?: number;
    /** Whether any hub run of the crew reported a cost: until one does, `spentUsd` 0 means unknown, not free. */
    costKnown?: boolean;
    /** Why the runtime stopped the crew itself: the campaign's cap, or a budget at its limit. */
    stopReason?: "cost_cap" | "budget" | null;
    /** The hub login of who started or resumed the crew last: the person its hub runs are counted against. */
    startedBy?: string | null;
    /** Ask before acting: every task waits for a person's confirmation before its model call. */
    askFirst?: boolean;
  };
  agents: Partial<Record<CrewRole, AgentState>>;
  tasks: Record<string, TaskState>;
  order: string[];
  gates: { angle: { total: number | null; passed: boolean } | null; review: GateResult[] | null };
  interrupts: Interrupt[];
  notes?: CrewNote[];
};

export type RunTrack = {
  cursor: number;
  tr: TranslatorState;
  task: string;
  taskId: string;
  agent: string;
  title: string;
  finished: boolean;
  /** The USD this run added to the crew's spend so far (and to its task's and agent's once `booked`). */
  counted?: number;
  /** Whether `counted` went to its task and agent: done when the run ends; later figures add their change. */
  booked?: boolean;
  /** The hub's trace and final spend of an ended run: still to read ("pending", tried `traceTries` times), read, or
   * given up after TRACE_TRIES failures. */
  trace?: "pending" | "done" | "failed";
  traceTries?: number;
};

/** How many syncs try to read an ended run's trace before its agent's tool counts stay as the thread saw them. */
export const TRACE_TRIES = 3;

export type CrewInternal = {
  runs: Record<string, RunTrack>;
  /** The tasks each pending interrupt holds. */
  held: Record<string, string[]>;
  counters: { tool: number; interrupt: number };
  /** The approval gates are being read: one replica reads them. */
  reviewing: boolean;
};

/** What the runtime reads of the campaign, outside the thread's lock. */
export interface CampaignFacts {
  angleTotal(): Promise<number | null>;
  /** Whether a person who may sign it approved the angle as it stands; none: the score alone opens production. */
  angleApproved?(): Promise<boolean>;
  /** The brief the prompts carry: the campaign's C.R.E.A.T.E steps as text. */
  brief(): Promise<string>;
  brain(): Promise<{ banned: BannedTerm[]; standards: Standard[] }>;
  /** The live design brief of a format as Markdown, or null: the Visual task reads it before it builds its image prompt. */
  designBrief?(format: string): Promise<string | null>;
  /** The seven approval gates as they stand. */
  gates(): Promise<GateResult[]>;
  /** The space's approved knowledge the prompts carry (brain layers and documents inside their window), and what was
   * left out with why. Optional: without it the prompts carry the brief alone. */
  knowledge?(): Promise<CrewKnowledge>;
}

export interface CrewKnowledge {
  text: string;
  included: { kind: string; id: string; title: string }[];
  excluded: { kind: string; id: string; title: string; why: string }[];
}

export interface CrewDeps {
  store: ThreadStore<CrewState, CrewInternal>;
  hub: HubCall;
  project: string;
  crew: CrewMember[];
  facts: CampaignFacts;
  /** The cost cap of the crew on a campaign, in USD (the preset's crew.json `runCapUsd`), over all its runs and
   * resumes; none: no cap. */
  capUsd?: number | null;
  /** The budgets the crew's hub runs count against; none: only the campaign's cap holds. */
  budget?: CrewBudget;
  /** A task's answer came in: called outside the thread's lock with the state it left. A hook that fails never stops
   * the crew. */
  onTaskDone?: (state: CrewState, key: string) => Promise<void>;
  now?: () => number;
  newRunId?: () => string;
}

/** The budgets as the crew sees them: whether its agents may run now (as `login`), and each hub run's latest figure. */
export interface CrewBudget {
  check(by: { agent: string | null; login: string | null }): Promise<{ ok: true } | { ok: false; message: string }>;
  record(run: { runId: number; agent: string; title: string; costUsd: number; login: string | null }): Promise<void>;
}

export class CrewError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export function initialCrewState(campaign: { id: string; title: string; sop: string }, crew: CrewMember[]): CrewState {
  const plan = planCampaign(campaign.sop);
  const bad = validatePlan(plan);
  if (bad) throw new Error(bad);
  const tasks: Record<string, TaskState> = {};
  for (const t of plan) {
    tasks[t.key] = { ...t, status: "pending", attempts: 0, hubTaskId: null, hubRunId: null, output: null, costUsd: 0, durationMs: 0, blocked: null, error: null, brain: null };
  }
  const agents: Partial<Record<CrewRole, AgentState>> = {};
  for (const m of crew) {
    agents[m.role] = { role: m.role, handle: m.handle, name: m.name, ceiling: ceilingOf(m.permissions), runs: [], costUsd: 0, durationMs: 0, inputTokens: 0, outputTokens: 0 };
  }
  return {
    campaign,
    crew: { status: "idle", runId: null, runs: 0, capUsd: null, spentUsd: 0, costKnown: false, stopReason: null },
    agents,
    tasks,
    order: plan.map((t) => t.key),
    gates: { angle: null, review: null },
    interrupts: [],
    notes: [],
  };
}

export function initialCrewInternal(): CrewInternal {
  return { runs: {}, held: {}, counters: { tool: 0, interrupt: 0 }, reviewing: false };
}

/** The approval interrupt's answer: approve, or name the tasks to do again. */
export const APPROVAL_SCHEMA = {
  type: "object",
  properties: {
    approved: { type: "boolean" },
    redo: { type: "array", items: { type: "string" } },
    note: { type: "string", maxLength: 2000 },
  },
  required: ["approved"],
  additionalProperties: false,
};

const enc = encodeURIComponent;
const json = { "Content-Type": "application/json" };
const obj = (v: unknown): Record<string, unknown> => (typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : {});
const num = (v: unknown): number => (typeof v === "number" && Number.isFinite(v) ? v : 0);
const clip = (s: string, n: number) => (s.length > n ? `${s.slice(0, n)}\n[cut at ${n} characters]` : s);

/** The hub takes a task of at most 16 KiB in UTF-8 (task_runs.MAX_TASK_BYTES) and answers 422 past it. A task that
 * reads the outputs of four tasks before it, in Vietnamese (two or three bytes a letter), passed it. One KiB is kept
 * for what the DLP masks may add. */
export const MAX_PROMPT_BYTES = 15 * 1024;

/** The prompt `build` makes at the largest scale whose UTF-8 size fits MAX_PROMPT_BYTES; at the smallest, cut by bytes. */
export function fitPrompt(build: (scale: number) => string, maxBytes = MAX_PROMPT_BYTES): string {
  const size = (s: string) => Buffer.byteLength(s, "utf8");
  for (let scale = 1; scale > 0.05; scale *= 0.75) {
    const text = build(scale);
    if (size(text) <= maxBytes) return text;
  }
  const tail = "\n[cut to fit the hub's task size]";
  let text = build(0.05);
  while (size(text) > maxBytes - size(tail)) text = text.slice(0, Math.floor(text.length * 0.9));
  return text + tail;
}

/** Every write's outcome: the hub runs to cancel and whether the approval gates are to be read, done outside the lock. */
interface After {
  cancel: number[];
  review: boolean;
}
const nothing = (): After => ({ cancel: [], review: false });

type Rec = ThreadRecord<CrewState, CrewInternal>;

export class CrewRuntime {
  private readonly now: () => number;
  private readonly newRunId: () => string;

  constructor(private readonly d: CrewDeps) {
    this.now = d.now ?? Date.now;
    this.newRunId = d.newRunId ?? (() => crypto.randomUUID());
  }

  private member(role: CrewRole): CrewMember {
    const m = this.d.crew.find((c) => c.role === role);
    if (!m) throw new CrewError(409, `the crew has no ${role}`);
    return m;
  }

  private ev(e: AGUIEvent, source?: string): Emitted {
    e.timestamp ??= this.now();
    return source ? { event: e, source } : { event: e };
  }

  /** A check the app makes, as one complete tool call of the run. */
  private tool(i: CrewInternal, name: string, args: unknown, result: unknown): Emitted[] {
    const toolCallId = `app-${name}-${++i.counters.tool}`;
    return [
      this.ev({ type: EventType.TOOL_CALL_START, toolCallId, toolCallName: name }),
      this.ev({ type: EventType.TOOL_CALL_ARGS, toolCallId, delta: JSON.stringify(args) }),
      this.ev({ type: EventType.TOOL_CALL_END, toolCallId }),
      this.ev({ type: EventType.TOOL_CALL_RESULT, messageId: `${toolCallId}-result`, toolCallId, content: JSON.stringify(result), role: "tool" }),
    ];
  }

  // ---- starting and resuming ------------------------------------------------------------------------------------

  /** A new run of the crew: the first, a resume after a stop or a failure, or the answer to the pending interrupts. */
  async start(input: { runId?: string; resume?: ResumeEntry[]; by?: string | null } = {}): Promise<{ runId: string; status: CrewStatus }> {
    // A budget at its limit refuses a run that would go on; answering an interrupt with a stop or an approval spends
    // nothing and goes through.
    const budget = this.d.budget ? await this.d.budget.check({ agent: null, login: input.by ?? null }) : ({ ok: true } as const);
    const out = await this.d.store.write((c) => {
      const { state: s, internal: i } = c;
      const events: Emitted[] = [];
      if (s.crew.status === "running") throw new CrewError(409, "the crew is already running");
      const resume = input.resume ?? [];
      const pending = s.interrupts;
      for (const e of resume) if (!pending.some((p) => p.id === e.interruptId)) throw new CrewError(400, `no pending interrupt ${e.interruptId}`);
      const missing = pending.filter((p) => !resume.some((e) => e.interruptId === p.id));
      if (missing.length) throw new CrewError(400, `answer every pending interrupt first: ${missing.map((m) => m.id).join(", ")}`);

      let verdict: "continue" | "cancelled" | "approved" = "continue";
      let note: string | undefined;
      for (const p of pending) {
        const e = resume.find((r) => r.interruptId === p.id)!;
        const held = i.held[p.id] ?? [];
        if (e.status === "cancelled") {
          verdict = "cancelled";
          continue;
        }
        if (p.reason === "approval") {
          const pay = obj(e.payload);
          note = typeof pay.note === "string" ? pay.note : undefined;
          if (pay.approved === true) {
            if (verdict === "continue") verdict = "approved";
            continue;
          }
          const redo = (Array.isArray(pay.redo) ? pay.redo : []).filter((k): k is string => typeof k === "string" && k in s.tasks);
          if (!redo.length) throw new CrewError(400, "name the tasks to do again, or approve");
          for (const k of downstream(Object.values(s.tasks), redo)) reset(s.tasks[k]!);
          // Why the work came back (a sign-off's request for changes and its open pins) goes to each agent redoing a
          // task, in the prompt of its next task.
          if (note?.trim()) {
            for (const role of new Set(redo.map((k) => s.tasks[k]!.role))) {
              (s.notes ??= []).push({ id: `note-${p.id}-${role}`, to: role, from: "review", text: note.trim(), at: this.now(), delivered: null });
            }
            if (s.notes && s.notes.length > 200) s.notes.splice(0, s.notes.length - 200);
          }
          s.gates.review = null;
          i.reviewing = false;
        } else {
          // An angle rescored, a brief cleaned up or a model call confirmed: the held tasks try again.
          for (const k of held) {
            const task = s.tasks[k];
            if (task?.status === "blocked") Object.assign(task, { status: "pending", blocked: null, ...(p.reason === "confirm_spend" ? { confirmed: true } : {}) });
          }
        }
      }
      i.held = {};
      s.interrupts = [];
      // What a stop or a failure left goes again.
      for (const t of Object.values(s.tasks)) if (t.status === "stopped" || t.status === "failed") Object.assign(t, { status: "pending", error: null });
      // A model call left unconfirmed asks again on the next run.
      for (const t of Object.values(s.tasks)) if (t.status === "blocked" && t.blocked?.reason === "confirm_spend") Object.assign(t, { status: "pending", blocked: null });

      // The cap bounds the campaign's spend: a resume goes on with what the crew spent before it.
      const cap = this.d.capUsd ?? null;
      const spentBefore = s.crew.spentUsd ?? 0;
      if (verdict === "continue" && cap !== null && spentBefore >= cap) {
        throw new CrewError(409, `the crew spent ${usd(spentBefore)} of the campaign's ${usd(cap)} cap`);
      }
      if (verdict === "continue" && !budget.ok) throw new CrewError(409, budget.message);
      const runId = input.runId ?? this.newRunId();
      const first = s.crew.status === "idle";
      s.crew.runId = runId;
      s.crew.runs += 1;
      s.crew.capUsd = cap;
      s.crew.spentUsd = spentBefore;
      s.crew.stopReason = null;
      if (input.by !== undefined) s.crew.startedBy = input.by;
      events.push(this.ev({ type: EventType.RUN_STARTED, threadId: c.id, runId }));
      if (verdict === "cancelled") {
        s.crew.status = "stopped";
        events.push(this.ev({ type: EventType.RUN_FINISHED, threadId: c.id, runId, outcome: { type: "cancelled" } }));
      } else if (verdict === "approved") {
        s.crew.status = "done";
        events.push(this.ev({ type: EventType.RUN_FINISHED, threadId: c.id, runId, outcome: { type: "success" }, result: { approved: true, ...(note ? { note } : {}) } }));
      } else {
        s.crew.status = "running";
        if (first) {
          // The Lead's plan, as the run's first tool call.
          events.push(
            ...this.tool(i, "plan_tasks", { sop: s.campaign.sop }, { tasks: s.order.map((k) => ({ key: k, role: s.tasks[k]!.role, dependsOn: s.tasks[k]!.dependsOn })) }),
          );
        }
      }
      return { events, state: s, internal: i, result: { runId, status: s.crew.status } };
    });
    if (out.status === "running") await this.advance();
    return out;
  }

  /** Start again after a stop or a failure. */
  resume(by?: string | null): Promise<{ runId: string; status: CrewStatus }> {
    return this.start(by === undefined ? {} : { by });
  }

  // ---- advancing ------------------------------------------------------------------------------------------------

  /** Dispatch every task that can run now, in parallel, until none can; then end the run if it is waiting or done. */
  async advance(): Promise<void> {
    for (let pass = 0; pass < 100; pass++) {
      const cur = await this.d.store.read();
      if (cur.state.crew.status !== "running") return;
      const ready = readyTasks(Object.values(cur.state.tasks));
      const needsAngle = ready.some((t) => t.needsAngle);
      const angle = needsAngle ? await this.d.facts.angleTotal() : undefined;
      const approved = needsAngle && this.d.facts.angleApproved ? await this.d.facts.angleApproved() : true;
      const refused = await this.budgetRefusal(cur.state, ready);
      const claimed = await this.d.store.write((c) => {
        const events: Emitted[] = [];
        const after = nothing();
        if (refused && c.state.crew.status === "running") {
          // A budget at its limit: what runs stops and nothing more is dispatched, as at the campaign's cap.
          after.cancel.push(...this.halt(c, events));
          c.state.crew.status = "stopped";
          c.state.crew.stopReason = "budget";
          events.push(this.ev({ type: EventType.RUN_ERROR, message: refused, code: "budget" }));
          return { events, state: c.state, internal: c.internal, result: { keys: [] as string[], after } };
        }
        const keys = this.claim(c, angle, approved, events);
        this.settle(c, events, after);
        return { events, state: c.state, internal: c.internal, result: { keys, after } };
      });
      await this.after(claimed.after);
      if (!claimed.keys.length) return;
      await Promise.all(claimed.keys.map((k) => this.dispatch(k)));
    }
  }

  /** Why a budget refuses the agents of the tasks ready now; null when every one may run. */
  private async budgetRefusal(s: CrewState, ready: TaskState[]): Promise<string | null> {
    if (!this.d.budget || !ready.length) return null;
    const login = s.crew.startedBy ?? null;
    const handles = [...new Set(ready.map((t) => this.d.crew.find((m) => m.role === t.role)?.handle ?? null))];
    for (const agent of handles) {
      const v = await this.d.budget.check({ agent, login });
      if (!v.ok) return v.message;
    }
    return null;
  }

  /** A hub run's latest figure, in the budgets' ledger; a ledger that fails never stops the crew. */
  private async recordSpend(spend: Parameters<CrewBudget["record"]>[0] | null): Promise<void> {
    if (!spend || !this.d.budget) return;
    await this.d.budget.record(spend).catch((e) => console.error("budget ledger", e));
  }

  private claim(c: Rec, angle: number | null | undefined, approved: boolean, events: Emitted[]): string[] {
    const { state: s, internal: i } = c;
    if (s.crew.status !== "running") return [];
    const ready = readyTasks(Object.values(s.tasks));
    const scored = typeof angle === "number" && angle >= PASS_MARK;
    const passed = scored && approved;
    if (angle !== undefined && ready.some((t) => t.needsAngle)) {
      s.gates.angle = { total: angle, passed };
      events.push(...this.tool(i, "angle_gate", { pass_mark: PASS_MARK, max_score: MAX_SCORE }, { total: angle, approved, passed }));
    }
    const keys: string[] = [];
    for (const t of ready) {
      if (t.needsAngle && angle === undefined) continue;
      if (t.needsAngle && !passed) {
        t.status = "blocked";
        t.blocked = {
          reason: "angle_gate",
          message:
            angle === null
              ? `score the angle first: ${PASS_MARK}/${MAX_SCORE} opens production`
              : scored
                ? `the angle at ${angle}/${MAX_SCORE} waits for a Creative Director's approval`
                : `the angle scored ${angle}/${MAX_SCORE}, under ${PASS_MARK}`,
        };
        continue;
      }
      if (s.crew.askFirst && !t.confirmed) {
        t.status = "blocked";
        t.blocked = { reason: "confirm_spend", message: `${t.title} calls a model as ${t.role}: confirm to go on` };
        continue;
      }
      t.confirmed = false;
      t.status = "dispatching";
      t.attempts += 1;
      events.push(this.ev({ type: EventType.STEP_STARTED, stepName: t.key }));
      keys.push(t.key);
    }
    return keys;
  }

  /** End the run when nothing more can happen in it: a failure, tasks waiting for a person, or the plan done. */
  private settle(c: Rec, events: Emitted[], after: After) {
    const { state: s, internal: i } = c;
    if (s.crew.status !== "running") return;
    const runId = s.crew.runId!;
    const cap = s.crew.capUsd ?? null;
    const spent = s.crew.spentUsd ?? 0;
    if (cap !== null && spent >= cap) {
      // The campaign's cap is reached: what runs stops, nothing more is dispatched, and a resume is refused.
      after.cancel.push(...this.halt(c, events));
      s.crew.status = "stopped";
      s.crew.stopReason = "cost_cap";
      events.push(this.ev({ type: EventType.RUN_ERROR, message: `the crew spent ${usd(spent)} of the campaign's ${usd(cap)} cap`, code: "cost_cap" }));
      return;
    }
    const tasks = Object.values(s.tasks);
    const failed = tasks.filter((t) => t.status === "failed");
    if (failed.length) {
      after.cancel.push(...this.halt(c, events));
      s.crew.status = "failed";
      const message = failed.map((t) => `${t.key}: ${t.error ?? "failed"}`).join("; ");
      events.push(this.ev({ type: EventType.RUN_ERROR, message, code: "task_failed" }));
      return;
    }
    if (tasks.some((t) => t.status === "dispatching" || t.status === "running")) return;
    if (readyTasks(tasks).length) return;
    if (tasks.every((t) => t.status === "done")) {
      if (!i.reviewing) {
        i.reviewing = true;
        after.review = true;
      }
      return;
    }
    const blocked = tasks.filter((t) => t.status === "blocked");
    if (!blocked.length) return;
    const interrupts: Interrupt[] = [];
    const angle = blocked.filter((t) => t.blocked?.reason === "angle_gate");
    if (angle.length) {
      const id = `${runId}:angle-${++i.counters.interrupt}`;
      interrupts.push(interrupt(id, "angle_gate", `${angle[0]!.blocked!.message}: rescore or approve the angle, then resume`));
      i.held[id] = angle.map((t) => t.key);
    }
    for (const t of blocked.filter((b) => b.blocked?.reason === "dlp_block")) {
      const id = `${runId}:dlp-${++i.counters.interrupt}`;
      interrupts.push(interrupt(id, "dlp_block", `the DLP policy blocked the prompt of ${t.key}: ${t.blocked!.message}`));
      i.held[id] = [t.key];
    }
    for (const t of blocked.filter((b) => b.blocked?.reason === "confirm_spend")) {
      const id = `${runId}:confirm-${++i.counters.interrupt}`;
      interrupts.push(interrupt(id, "confirm_spend", t.blocked!.message));
      i.held[id] = [t.key];
    }
    s.interrupts = interrupts;
    s.crew.status = "waiting";
    events.push(this.ev({ type: EventType.RUN_FINISHED, threadId: c.id, runId, outcome: { type: "interrupt", interrupts } }));
  }

  /** Stop what runs: its steps end, its subagents end cancelled; answers the hub runs to cancel. */
  private halt(c: Rec, events: Emitted[]): number[] {
    const { state: s, internal: i } = c;
    for (const t of Object.values(s.tasks)) {
      if (t.status === "dispatching" || t.status === "running") {
        t.status = "stopped";
        events.push(this.ev({ type: EventType.STEP_FINISHED, stepName: t.key }));
      }
    }
    const cancel: number[] = [];
    for (const [id, r] of Object.entries(i.runs)) {
      if (r.finished) continue;
      r.finished = true;
      // What it spent so far goes to its task and agent; the hub's trace and final spend are read on the next syncs.
      book(s, r);
      r.trace = "pending";
      r.traceTries = 0;
      events.push(...endRun(ctxOf(Number(id), r), r.tr, "cancelled", { message: "the crew was stopped" }).map((e) => this.ev(e)));
      cancel.push(Number(id));
    }
    return cancel;
  }

  private async after(a: After) {
    await Promise.all(a.cancel.map((id) => this.cancelRun(id)));
    if (a.review) await this.review();
  }

  private async cancelRun(runId: number) {
    const res = await this.d.hub(`/v1/projects/${enc(this.d.project)}/runs/${runId}/cancel`, { method: "POST", headers: json, body: "{}" }).catch(() => null);
    // A run that already ended answers 409: nothing to cancel.
    if (res && !res.ok && res.status !== 409 && res.status !== 404) throw new HubError(res.status, `the hub refused to cancel run ${runId} (${res.status})`);
  }

  // ---- dispatching ----------------------------------------------------------------------------------------------

  private prompt(s: CrewState, t: TaskState, brief: string, notes: CrewNote[], knowledge = "", designBrief: string | null = null): string {
    const done = t.dependsOn.map((k) => s.tasks[k]).filter((d): d is TaskState => Boolean(d?.output));
    return fitPrompt((scale) => {
      const n = (chars: number) => Math.max(200, Math.floor(chars * scale));
      const earlier = done.map((d) => `## ${d.title} (${d.role})\n${clip(d.output!, n(4000))}`);
      return [
        `Task: ${t.title}.`,
        t.format ? `Format: ${t.format}.` : "",
        t.instructions ? `## How to answer\n${t.instructions}` : "",
        designBrief ? `## Design brief of the ${t.format} (read it before you build the image prompt)\n${clip(designBrief, n(6000))}` : "",
        `## Brief\n${clip(brief, n(8000))}`,
        knowledge ? `## Brand knowledge (approved)\n${clip(knowledge, n(6000))}` : "",
        earlier.length ? `## What the crew did before\n${earlier.join("\n\n")}` : "",
        notes.length ? `## Messages from the team\n${notes.map((x) => `- ${x.from}: ${clip(x.text, n(2000))}`).join("\n")}` : "",
      ]
        .filter(Boolean)
        .join("\n\n");
    });
  }

  /** One claimed task: brain check and DLP inspection of its prompt, then its hub task run under its agent's profile. */
  private async dispatch(key: string): Promise<void> {
    const cur = await this.d.store.read();
    const t = cur.state.tasks[key]!;
    const member = this.member(t.role);
    const [brief, brain, knowledge] = await Promise.all([
      this.d.facts.brief(),
      this.d.facts.brain(),
      // Knowledge that cannot be read leaves the prompt with the brief alone; it never stops the task.
      this.d.facts.knowledge ? this.d.facts.knowledge().catch((): CrewKnowledge => ({ text: "", included: [], excluded: [] })) : Promise.resolve(null),
    ]);
    const notes = notesFor(cur.state, t.role);
    // The Visual task reads the design brief of its format as it stands now, so a person's edit of it counts.
    const designBrief = t.role === "visual" && t.format ? await this.d.facts.designBrief?.(t.format).catch(() => null) : null;
    // The knowledge and the design brief go in the prompt, so they pass the brain check and the DLP inspection below with the rest.
    const text = this.prompt(cur.state, t, brief, notes, knowledge?.text ?? "", designBrief ?? null);
    const check = checkBrain(text, brain);
    const runId = cur.state.crew.runId;
    type Sent = { task_id: string | number; run_id: number; attempt?: number; state?: string };
    let res: { kind: "sent"; inspection: Inspection; answer: Sent } | { kind: "blocked"; inspection: Inspection } | { kind: "error"; message: string };
    try {
      const g = await dispatchInspected(this.d.hub, this.d.project, text, async (cleared) => {
        const r = await this.d.hub(`/v1/projects/${enc(this.d.project)}/task-runs`, {
          method: "POST",
          headers: json,
          body: JSON.stringify({
            task: cleared,
            // A fixed title from the plan: only the inspected text and ids leave, never the campaign's title.
            title: `Crew: ${t.title}`,
            profile: member.handle,
            input: { campaign: cur.state.campaign.id, crew_run: runId, task: key, role: t.role, attempt: t.attempts },
          }),
        });
        if (!r.ok) throw new HubError(r.status, `the hub refused the task run (${r.status})`);
        return (await r.json()) as Sent;
      });
      res = g.status === "blocked" ? { kind: "blocked", inspection: g.inspection } : { kind: "sent", inspection: g.inspection, answer: g.result };
    } catch (e) {
      res = { kind: "error", message: e instanceof Error ? e.message : "the dispatch failed" };
    }
    const after = await this.d.store.write((c) => {
      const { state: s, internal: i } = c;
      const task = s.tasks[key]!;
      const events: Emitted[] = [];
      const after = nothing();
      if (knowledge) {
        events.push(
          ...this.tool(
            i,
            "knowledge",
            { task: key },
            { included: knowledge.included.map((k) => `${k.kind}:${k.title}`), excluded: knowledge.excluded.map((k) => `${k.kind}:${k.title} (${k.why})`) },
          ),
        );
      }
      events.push(
        ...this.tool(i, "brain_check", { task: key, of: "prompt", chars: text.length }, brainResult(check)),
        ...this.tool(
          i,
          "dlp_inspect",
          { task: key, chars: text.length },
          res.kind === "error" ? { error: res.message } : { mode: res.inspection.mode, blocked: res.inspection.blocked, findings: res.inspection.findings },
        ),
      );
      if (task.status !== "dispatching") {
        // Stopped while the hub was asked: the run it made goes too.
        if (res.kind === "sent") after.cancel.push(res.answer.run_id);
        return { events, state: s, internal: i, result: after };
      }
      if (res.kind === "blocked") {
        task.status = "blocked";
        task.blocked = { reason: "dlp_block", message: res.inspection.findings.map((f) => `${f.kind} x${f.count}`).join(", ") || "blocked" };
        events.push(this.ev({ type: EventType.STEP_FINISHED, stepName: key }));
      } else if (res.kind === "error") {
        task.status = "failed";
        task.error = res.message;
        events.push(this.ev({ type: EventType.STEP_FINISHED, stepName: key }));
      } else {
        const run = res.answer.run_id;
        for (const n of s.notes ?? []) if (notes.some((x) => x.id === n.id) && !n.delivered) n.delivered = "prompt";
        task.status = "running";
        task.hubTaskId = String(res.answer.task_id);
        task.hubRunId = run;
        const agent = s.agents[task.role];
        if (agent && !agent.runs.includes(run)) agent.runs.push(run);
        const track: RunTrack = { cursor: 0, tr: freshTranslator(), task: key, taskId: String(res.answer.task_id), agent: member.handle, title: task.title, finished: false };
        i.runs[String(run)] = track;
        events.push(...beginRun(ctxOf(run, track), track.tr).map((e) => this.ev(e, `hub:${run}:0`)));
      }
      this.settle(c, events, after);
      return { events, state: s, internal: i, result: after };
    });
    await this.after(after);
  }

  // ---- reading the hub's runs ---------------------------------------------------------------------------------

  /** Read every run the crew follows: their new events, and the end of those that ended; then go on. */
  async sync(): Promise<void> {
    const cur = await this.d.store.read();
    const runs = Object.entries(cur.internal.runs).filter(([, r]) => !r.finished);
    const late = Object.entries(cur.internal.runs).filter(([, r]) => r.finished && r.trace === "pending");
    await Promise.all([
      ...runs.map(([id, r]) => this.syncRun(Number(id), r).catch(() => {})),
      ...late.map(([id]) => this.syncLate(Number(id)).catch(() => {})),
    ]);
    await this.advance();
  }

  private async getJson(path: string): Promise<Record<string, unknown>> {
    const res = await this.d.hub(path, { method: "GET" });
    if (!res.ok) throw new HubError(res.status, `the hub answered ${res.status}`);
    return obj(await res.json());
  }

  private async syncRun(runId: number, r: RunTrack): Promise<void> {
    const p = enc(this.d.project);
    const task = await this.getJson(`/v1/projects/${p}/task-runs/${enc(r.taskId)}`);
    const got: AcpEvent[] = [];
    let cursor = r.cursor;
    let runState: unknown = null;
    let more = false;
    for (let page = 0; page < 20; page++) {
      const ans = await this.getJson(`/v1/projects/${p}/runs/${runId}/events` + `?after=${cursor}`);
      runState = ans.state;
      const evs = (Array.isArray(ans.events) ? ans.events : []) as AcpEvent[];
      got.push(...evs);
      if (evs.length) cursor = evs[evs.length - 1]!.seq;
      more = Boolean(ans.more) && evs.length > 0;
      if (!more) break;
    }
    const retried = typeof task.run_id === "number" && task.run_id !== runId;
    const taskState = retried ? "lost" : isFinal(task.state) ? task.state : isFinal(runState) ? runState : null;
    // A run ends in the thread only once all its events are read: the next sync reads the pages this one left.
    const ended = more ? null : (taskState as FinalRunState | null);
    // The run itself on every sync: its `spend` is the hub's ledger of what it spent, kept up to date while it runs.
    const run = await this.getJson(`/v1/projects/${p}/runs/${runId}`).catch(() => null);
    // The hub's trace of the run: its tool calls, counted once it ended.
    const traced = ended ? await this.getJson(`/v1/projects/${p}/runs/${runId}/tool-stats`).catch(() => null) : null;
    const brain = ended === "done" ? await this.d.facts.brain() : null;
    const output = typeof task.output === "string" ? task.output : task.output == null ? "" : JSON.stringify(task.output);

    let spend: Parameters<CrewBudget["record"]>[0] | null = null;
    let doneTask: { state: CrewState; key: string } | null = null;
    const after = await this.d.store.write((c) => {
      const { state: s, internal: i } = c;
      const events: Emitted[] = [];
      const after = nothing();
      const track = i.runs[String(runId)];
      if (!track || track.finished) return { events, result: after };
      const ctx = ctxOf(runId, track);
      const agent = s.agents[s.tasks[track.task]!.role];
      const before = { ...track.tr.usage };
      for (const e of got) {
        if (e.seq <= track.cursor) continue;
        events.push(...translate(e, ctx, track.tr).map((x) => this.ev(x, `hub:${runId}:${e.seq}`)));
        track.cursor = e.seq;
      }
      if (agent) {
        agent.inputTokens += track.tr.usage.inputTokens - before.inputTokens;
        agent.outputTokens += track.tr.usage.outputTokens - before.outputTokens;
      }
      // What the run spent so far counts against the cap at once: the hub's ledger, else its usage events; a run the
      // hub did not answer for keeps the figure it had.
      const spent = run ? spentOf(run, track.tr) : null;
      count(s, track, spent ?? { costUsd: Math.max(track.counted ?? 0, track.tr.usage.costUsd), known: Boolean(track.tr.usage.costReported) });
      spend = { runId, agent: track.agent, title: track.title, costUsd: track.counted ?? 0, login: s.crew.startedBy ?? null };
      if (ended) {
        track.finished = true;
        events.push(...endRun(ctx, track.tr, ended, ended === "done" ? { result: { output: clip(output, 2000) } } : {}).map((e) => this.ev(e, `hub:${runId}:end`)));
        const t = s.tasks[track.task]!;
        book(s, track);
        // A trace the hub did not give is read again on the next syncs; until then the counts are the thread's.
        if (agent && traced) addTrace(agent, runId, traced);
        track.trace = traced ? "done" : "pending";
        track.traceTries = traced ? 0 : 1;
        if (spent) t.durationMs += spent.durationMs;
        if (agent && spent) {
          agent.durationMs += spent.durationMs;
          // The run's own usage wins over the sum of its usage events, when it has one.
          if (spent.tokens) {
            agent.inputTokens += spent.tokens.input - track.tr.usage.inputTokens;
            agent.outputTokens += spent.tokens.output - track.tr.usage.outputTokens;
          }
        }
        if (t.hubRunId === runId && t.status === "running") {
          if (retried) {
            // The worker lost the run and the hub goes on with the next attempt: follow it.
            const next = task.run_id as number;
            t.hubRunId = next;
            if (agent && !agent.runs.includes(next)) agent.runs.push(next);
            // A fresh track: the lost run's spend stays counted and booked on its own track, never carried over.
            const nt: RunTrack = { cursor: 0, tr: freshTranslator(), task: track.task, taskId: track.taskId, agent: track.agent, title: track.title, finished: false };
            i.runs[String(next)] = nt;
            events.push(...beginRun(ctxOf(next, nt), nt.tr).map((e) => this.ev(e, `hub:${next}:0`)));
          } else if (ended === "done") {
            t.status = "done";
            t.output = output;
            const check = checkBrain(output, brain!);
            t.brain = brainResult(check);
            events.push(...this.tool(i, "brain_check", { task: t.key, of: "output", chars: output.length }, t.brain));
            events.push(this.ev({ type: EventType.STEP_FINISHED, stepName: t.key }));
            doneTask = { state: structuredClone(s), key: t.key };
          } else {
            t.status = "failed";
            t.error = typeof task.error === "string" ? task.error : `the hub run ${runId} ended ${ended}`;
            events.push(this.ev({ type: EventType.STEP_FINISHED, stepName: t.key }));
          }
        }
      }
      this.settle(c, events, after);
      return { events, state: s, internal: i, result: after };
    });
    await this.recordSpend(spend);
    const done = doneTask as { state: CrewState; key: string } | null;
    if (done && this.d.onTaskDone) await this.d.onTaskDone(done.state, done.key).catch((e) => console.error("crew task hook", e));
    await this.after(after);
  }

  /** An ended run whose trace is still to read (its fetch failed, or the crew cancelled it): its trace, and the hub's
   * final figure of what it spent. After TRACE_TRIES failed tries its agent's tool counts stay the thread's. */
  private async syncLate(runId: number): Promise<void> {
    const p = enc(this.d.project);
    const [traced, run] = await Promise.all([
      this.getJson(`/v1/projects/${p}/runs/${runId}/tool-stats`).catch(() => null),
      this.getJson(`/v1/projects/${p}/runs/${runId}`).catch(() => null),
    ]);
    let spend: Parameters<CrewBudget["record"]>[0] | null = null;
    const after = await this.d.store.write((c) => {
      const { state: s, internal: i } = c;
      const events: Emitted[] = [];
      const after = nothing();
      const track = i.runs[String(runId)];
      if (!track || track.trace !== "pending") return { events, result: after };
      if (run) {
        count(s, track, spentOf(run, track.tr));
        spend = { runId, agent: track.agent, title: track.title, costUsd: track.counted ?? 0, login: s.crew.startedBy ?? null };
      }
      const role = s.tasks[track.task]?.role;
      const agent = role ? s.agents[role] : undefined;
      if (traced) {
        if (agent) addTrace(agent, runId, traced);
        track.trace = "done";
      } else {
        track.traceTries = (track.traceTries ?? 0) + 1;
        if (track.traceTries >= TRACE_TRIES) track.trace = "failed";
      }
      this.settle(c, events, after);
      return { events, state: s, internal: i, result: after };
    });
    await this.recordSpend(spend);
    await this.after(after);
  }

  // ---- the approval ---------------------------------------------------------------------------------------------

  /** Every task done: the seven approval gates, then the interrupt a person answers to approve or send work back. */
  private async review(): Promise<void> {
    const gates = await this.d.facts.gates().catch(() => null);
    await this.d.store.write((c) => {
      const { state: s, internal: i } = c;
      const events: Emitted[] = [];
      if (s.crew.status !== "running") return { events, result: null };
      const runId = s.crew.runId!;
      if (!gates) {
        i.reviewing = false;
        s.crew.status = "failed";
        events.push(this.ev({ type: EventType.RUN_ERROR, message: "the approval gates could not be read", code: "gates_unavailable" }));
        return { events, state: s, internal: i, result: null };
      }
      for (const g of gates) events.push(...this.tool(i, "approval_gate", { gate: g.key, label: g.label }, { passed: g.passed, detail: g.detail }));
      s.gates.review = gates;
      const failing = gates.filter((g) => !g.passed);
      const id = `${runId}:approval-${++i.counters.interrupt}`;
      const message = failing.length
        ? `the crew is done; ${failing.length} of ${gates.length} gates fail (${failing.map((g) => g.key).join(", ")}): approve, or name the tasks to do again`
        : `the crew is done and all ${gates.length} gates pass: approve, or name the tasks to do again`;
      s.interrupts = [interrupt(id, "approval", message, undefined, APPROVAL_SCHEMA)];
      i.held[id] = [];
      i.reviewing = false;
      s.crew.status = "waiting";
      events.push(this.ev({ type: EventType.RUN_FINISHED, threadId: c.id, runId, outcome: { type: "interrupt", interrupts: s.interrupts } }));
      return { events, state: s, internal: i, result: null };
    });
  }

  // ---- messages -------------------------------------------------------------------------------------------------

  /** A person's message to one agent: in the thread at once, then to the agent's hub run if one can take it (the hub
   * takes a message for a run that is queued or held), otherwise in the prompt of the agent's next task. The DLP
   * policy reads it first, since either way it leaves for a model. */
  async message(input: { to: CrewRole; from: string; text: string }): Promise<{ id: string; delivered: "live" | null }> {
    const member = this.member(input.to);
    const inspection = await inspectText(this.d.hub, this.d.project, input.text);
    if (inspection.blocked) {
      const kinds = inspection.findings.map((f) => f.kind).join(", ") || "blocked";
      throw new CrewError(422, `the DLP policy blocks this message (${kinds}): take the confidential data out and send it again`);
    }
    const id = `note-${this.newRunId()}`;
    const live = await this.d.store.write((c) => {
      const { state: s, internal: i } = c;
      const messageId = `user-${id}`;
      const metadata = { evo: { to: member.handle, role: input.to } };
      const events: Emitted[] = [
        this.ev({ type: EventType.TEXT_MESSAGE_START, messageId, role: "user", name: input.from, metadata }),
        this.ev({ type: EventType.TEXT_MESSAGE_CONTENT, messageId, delta: input.text }),
        this.ev({ type: EventType.TEXT_MESSAGE_END, messageId }),
      ];
      (s.notes ??= []).push({ id, to: input.to, from: input.from, text: input.text, at: this.now(), delivered: null });
      if (s.notes.length > 200) s.notes.splice(0, s.notes.length - 200);
      const run = Object.entries(i.runs).find(([, r]) => !r.finished && r.agent === member.handle);
      return { events, state: s, internal: i, result: run ? Number(run[0]) : null };
    });
    if (live === null) return { id, delivered: null };
    const res = await this.d
      .hub(`/v1/projects/${enc(this.d.project)}/runs/${live}/messages`, { method: "POST", headers: json, body: JSON.stringify({ text: inspection.text }) })
      .catch(() => null);
    // 409: the run is past the point where its agent reads messages; 403: someone else started it. The note waits.
    if (!res?.ok) return { id, delivered: null };
    await this.d.store.write((c) => {
      const note = c.state.notes?.find((n) => n.id === id);
      if (note && !note.delivered) note.delivered = "live";
      return { state: c.state, result: null };
    });
    return { id, delivered: "live" };
  }

  /** Ask before acting, on or off: on, each task waits for a person's confirmation before its model call. */
  async setAskFirst(on: boolean): Promise<{ askFirst: boolean }> {
    return this.d.store.write((c) => {
      c.state.crew.askFirst = on;
      return { events: [], state: c.state, internal: c.internal, result: { askFirst: on } };
    });
  }

  // ---- stopping -------------------------------------------------------------------------------------------------

  /** Stop the whole crew: its hub runs are cancelled, the run ends cancelled; `resume` starts the stopped tasks again. */
  async stop(): Promise<{ status: CrewStatus; cancelled: number[] }> {
    const out = await this.d.store.write((c) => {
      const { state: s, internal: i } = c;
      const events: Emitted[] = [];
      if (s.crew.status !== "running" && s.crew.status !== "waiting") return { events, result: { status: s.crew.status, cancel: [] as number[] } };
      const wasRunning = s.crew.status === "running";
      const cancel = this.halt(c, events);
      s.interrupts = [];
      i.held = {};
      i.reviewing = false;
      s.crew.status = "stopped";
      if (wasRunning) events.push(this.ev({ type: EventType.RUN_FINISHED, threadId: c.id, runId: s.crew.runId!, outcome: { type: "cancelled" } }));
      return { events, state: s, internal: i, result: { status: s.crew.status, cancel } };
    });
    await Promise.all(out.cancel.map((id) => this.cancelRun(id).catch(() => {})));
    return { status: out.status, cancelled: out.cancel };
  }
}

/** The notes an agent has not had yet, the last ten. */
function notesFor(s: CrewState, role: CrewRole): CrewNote[] {
  return (s.notes ?? []).filter((n) => n.to === role && !n.delivered).slice(-10);
}

const round6 = (n: number) => Math.round(n * 1e6) / 1e6;
const usd = (n: number) => `${n.toFixed(2)} USD`;

/** Add a run's tool-stats answer to its agent's counts, once per run. */
export function addTrace(agent: AgentState, runId: number, stats: Record<string, unknown>) {
  if (agent.traced?.includes(runId)) return;
  const tools = (agent.tools ??= {});
  for (const raw of Array.isArray(stats.tools) ? stats.tools : []) {
    const t = obj(raw);
    const name = typeof t["gen_ai.tool.name"] === "string" ? (t["gen_ai.tool.name"] as string) : typeof t.name === "string" ? t.name : null;
    if (!name) continue;
    const cur = (tools[name] ??= { calls: 0, errors: 0 });
    cur.calls += num(t.calls);
    cur.errors += num(t.errors);
  }
  (agent.traced ??= []).push(runId);
}

function reset(t: TaskState) {
  Object.assign(t, { status: "pending", hubTaskId: null, hubRunId: null, output: null, blocked: null, error: null, brain: null, confirmed: false });
}

function ctxOf(runId: number, r: { agent: string; title: string }): RunContext {
  return { runId, agent: r.agent, title: r.title };
}

function brainResult(check: ReturnType<typeof checkBrain>) {
  return { passed: check.passed, banned: check.banned.map((b) => b.term), failed: check.standards.filter((x) => !x.passed).map((x) => x.label) };
}

/** What a hub run spent, from GET .../runs/{id}: its `spend.cost_usd`, the hub's ledger of the run's own usage reports
 * kept while it runs; else the cost its worker reported with its end (`usage`, the gateway's when it went through one);
 * else what its usage events reported. `known`: one of them reported a cost. Its time runs from its start to its end. */
export function spentOf(
  run: Record<string, unknown>,
  tr: TranslatorState,
): { costUsd: number; known: boolean; durationMs: number; tokens: { input: number; output: number } | null } {
  const usage = obj(run.usage);
  const gateway = obj(usage.gateway);
  const ledger = obj(run.spend).cost_usd;
  const reported = [ledger, usage.total_cost_usd, gateway.total_cost_usd, usage.cost_usd].find((v) => typeof v === "number" && Number.isFinite(v)) as number | undefined;
  const known = reported !== undefined || Boolean(tr.usage.costReported);
  const cost = reported ?? tr.usage.costUsd;
  const end = Date.parse(String(run.finished_at ?? run.ended_at ?? ""));
  const begin = Date.parse(String(run.started_at ?? run.leased_at ?? run.created_at ?? ""));
  const durationMs = num(run.duration_ms) || (num(run.seconds) ? num(run.seconds) * 1000 : Number.isFinite(end) && Number.isFinite(begin) && end >= begin ? end - begin : 0);
  const input = num(usage.input_tokens) || num(gateway.input_tokens);
  const output = num(usage.output_tokens) || num(gateway.output_tokens);
  return { costUsd: Math.round(cost * 1e6) / 1e6, known, durationMs, tokens: input || output ? { input, output } : null };
}

/** A run's latest figure of what it spent: its change goes to the crew's spend, and to its task's and agent's once
 * booked. */
function count(s: CrewState, track: RunTrack, spent: { costUsd: number; known: boolean }) {
  const change = spent.costUsd - (track.counted ?? 0);
  track.counted = spent.costUsd;
  if (spent.known) s.crew.costKnown = true;
  if (!change) return;
  s.crew.spentUsd = round6((s.crew.spentUsd ?? 0) + change);
  if (!track.booked) return;
  const t = s.tasks[track.task];
  if (t) t.costUsd = round6(t.costUsd + change);
  const agent = t ? s.agents[t.role] : undefined;
  if (agent) agent.costUsd = round6(agent.costUsd + change);
}

/** An ended run's spend goes to its task and agent, once. */
function book(s: CrewState, track: RunTrack) {
  if (track.booked) return;
  track.booked = true;
  const t = s.tasks[track.task];
  if (!t) return;
  t.costUsd = round6(t.costUsd + (track.counted ?? 0));
  const agent = s.agents[t.role];
  if (agent) agent.costUsd = round6(agent.costUsd + (track.counted ?? 0));
}
