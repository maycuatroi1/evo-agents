import { EventType, type AGUIEvent, type Interrupt } from "@ag-ui/core";
import type { AgentId } from "../design/agents";
import { applyPatch } from "../agui/patch";
import { parentToolCallOf } from "../agui/translate";
import { AXES, CREW_ROLES, type CrewRole } from "./roles";
import type { CrewState, TaskState } from "./runtime";

// What the crew screen shows, folded from the campaign thread's AG-UI events: the hourly timeline of each agent (the
// tasks it did, the one it runs with its progress, what waits on a person and what is queued), the subagents a hub run
// started (the events `translate` marks with their Agent call, `metadata.evo.parentToolCallId`), the conversation with
// the Lead, and the figures of one agent. Every figure comes from the thread: the runtime's state (src/lib/crew/
// runtime.ts) and the events of the hub runs it translated, with the hub's trace of each ended run. Nothing is guessed:
// a task that has not started has no time, so queued work sits after the now line in the order its dependencies give,
// and a run that sent no plan has no progress.

/** The design's agent of each crew role: its shape, colour and name (src/lib/design/agents.ts). */
export const ROLE_AGENT: Record<CrewRole, AgentId> = {
  lead: "lead",
  brand_guardian: "brand",
  compliance: "compliance",
  copywriter: "copy",
  visual: "visual",
  producer: "producer",
};

export const AGENT_ROLE = Object.fromEntries(Object.entries(ROLE_AGENT).map(([r, a]) => [a, r])) as Record<AgentId, CrewRole>;

/** The app's own checks, as the runtime records them, and the lane each is drawn on. */
const TICK_LANE: Record<string, CrewRole> = { dlp_inspect: "compliance", brain_check: "brand_guardian", angle_gate: "lead", approval_gate: "lead" };

export type Progress = { done: number; total: number } | null;

export interface StepSpan {
  start: number;
  end: number | null;
  /** The task's status when the span ended: read from the state change that follows STEP_FINISHED. */
  outcome: TaskState["status"] | null;
}

export interface ChildSpan {
  /** The Agent call's id, as the run's events carry it. */
  id: string;
  name: string;
  start: number;
  end: number | null;
  toolCalls: number;
  progress: Progress;
}

export interface RunSpan {
  /** The subagent run id, `hub-run-<id>`. */
  id: string;
  hubRunId: number;
  handle: string;
  title: string;
  start: number;
  end: number | null;
  outcome: "success" | "error" | null;
  progress: Progress;
  usageUsd: number;
  toolCalls: number;
  tools: Record<string, number>;
  children: ChildSpan[];
  /** The last event of the run. */
  last: number;
}

export interface Tick {
  role: CrewRole;
  name: string;
  at: number;
  task: string | null;
  /** The check stopped something: a blocked prompt, a failing brain check or gate. */
  flagged: boolean;
}

export type ChatItem =
  | { kind: "message"; id: string; at: number; from: "person" | CrewRole; name: string; to: CrewRole | null; text: string }
  | { kind: "handoff"; id: string; at: number; task: string; role: CrewRole }
  | { kind: "subagents"; id: string; at: number; role: CrewRole; count: number }
  | { kind: "run"; id: string; at: number; event: "started" | "waiting" | "stopped" | "done" | "error"; code: string | null; message: string | null };

export interface CrewFold {
  state: CrewState | null;
  steps: Record<string, StepSpan[]>;
  runs: Record<string, RunSpan>;
  ticks: Tick[];
  chat: ChatItem[];
  /** The first and the last time an event carries. */
  first: number | null;
  last: number | null;
  /** Steps that ended and wait for the state change that tells how. */
  settling: string[];
  /** Tool calls: name, arguments and the run they belong to, to read the app's checks and the Agent calls. */
  calls: Record<string, { name: string; args: string; sub: string | null; at: number }>;
  /** Streaming messages, by id. */
  open: Record<string, { item: Extract<ChatItem, { kind: "message" }> | null }>;
}

export function emptyFold(): CrewFold {
  return { state: null, steps: {}, runs: {}, ticks: [], chat: [], first: null, last: null, settling: [], calls: {}, open: {} };
}

const MAX_CHAT = 400;
const MAX_TICKS = 2000;

const obj = (v: unknown): Record<string, unknown> => (typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : {});
const str = (v: unknown): string | null => (typeof v === "string" ? v : null);

function parse(text: string): Record<string, unknown> {
  try {
    return obj(JSON.parse(text));
  } catch {
    return {};
  }
}

/** The role of a crew agent's profile handle. */
export function roleOfHandle(s: CrewState | null, handle: string): CrewRole | null {
  for (const r of CREW_ROLES) if (s?.agents[r]?.handle === handle) return r;
  return null;
}

/** The progress an ACP plan gives: its completed entries of all of them. */
export function planProgress(entries: unknown): Progress {
  if (!Array.isArray(entries) || entries.length === 0) return null;
  const done = entries.filter((e) => obj(e).status === "completed").length;
  return { done, total: entries.length };
}

/** The name of a subagent, from the arguments of the Agent call that started it. */
export function subagentName(args: string, fallback: string): string {
  const a = parse(args);
  const name = str(a.description) ?? str(a.subagent_type) ?? str(a.name);
  if (name?.trim()) return name.trim().slice(0, 80);
  const prompt = str(a.prompt);
  return prompt?.trim() ? prompt.trim().slice(0, 48) : fallback;
}

function lastOf<T>(list: T[] | undefined, ok: (x: T) => boolean): T | undefined {
  for (let i = (list?.length ?? 0) - 1; i >= 0; i--) if (ok(list![i]!)) return list![i];
  return undefined;
}

function push<T>(list: T[], item: T, max: number) {
  list.push(item);
  if (list.length > max) list.splice(0, list.length - max);
}

/**
 * Fold one more event into the screen's view of the thread. The fold is changed in place and returned, so the
 * screen folds each SSE event as it comes; folding the whole log from seq 1 gives the same view.
 */
export function foldCrewEvent(f: CrewFold, e: AGUIEvent): CrewFold {
  const at = typeof e.timestamp === "number" && Number.isFinite(e.timestamp) ? e.timestamp : (f.last ?? 0);
  const timed = e.type !== EventType.STATE_SNAPSHOT && e.type !== EventType.STATE_DELTA && at > 0;
  if (timed) {
    f.first = f.first === null ? at : Math.min(f.first, at);
    f.last = f.last === null ? at : Math.max(f.last, at);
  }
  const sub = "subagentRunId" in e && typeof e.subagentRunId === "string" ? e.subagentRunId : null;
  const run = sub ? f.runs[sub] : undefined;
  if (run && timed) run.last = Math.max(run.last, at);
  const parent = run ? parentToolCallOf(e) : null;
  const child = run && parent ? childOf(f, run, parent, at) : null;

  switch (e.type) {
    case EventType.STATE_SNAPSHOT:
      f.state = structuredClone(e.snapshot) as CrewState;
      settle(f);
      break;
    case EventType.STATE_DELTA:
      if (f.state) {
        try {
          f.state = applyPatch(f.state, e.delta);
        } catch {
          // A delta that does not apply: the next snapshot (a reconnection) puts the state right.
        }
      }
      settle(f);
      break;
    case EventType.RUN_STARTED:
      push(f.chat, { kind: "run", id: `run-${e.runId}`, at, event: "started", code: null, message: null }, MAX_CHAT);
      break;
    case EventType.RUN_FINISHED: {
      const outcome = obj(e.outcome).type;
      const event = outcome === "interrupt" ? "waiting" : outcome === "cancelled" ? "stopped" : "done";
      push(f.chat, { kind: "run", id: `end-${e.runId}`, at, event, code: null, message: null }, MAX_CHAT);
      break;
    }
    case EventType.RUN_ERROR:
      push(f.chat, { kind: "run", id: `err-${at}-${f.chat.length}`, at, event: "error", code: e.code ?? null, message: e.message }, MAX_CHAT);
      break;
    case EventType.STEP_STARTED: {
      (f.steps[e.stepName] ??= []).push({ start: at, end: null, outcome: null });
      const role = f.state?.tasks[e.stepName]?.role;
      if (role) push(f.chat, { kind: "handoff", id: `step-${e.stepName}-${at}`, at, task: e.stepName, role }, MAX_CHAT);
      break;
    }
    case EventType.STEP_FINISHED: {
      const open = lastOf(f.steps[e.stepName], (s) => s.end === null);
      if (open) {
        open.end = at;
        f.settling.push(e.stepName);
      }
      break;
    }
    case EventType.SUBAGENT_STARTED: {
      const hubRunId = Number(e.subagentRunId.replace(/^hub-run-/, ""));
      f.runs[e.subagentRunId] ??= {
        id: e.subagentRunId,
        hubRunId: Number.isFinite(hubRunId) ? hubRunId : 0,
        handle: e.name,
        title: e.description ?? "",
        start: at,
        end: null,
        outcome: null,
        progress: null,
        usageUsd: 0,
        toolCalls: 0,
        tools: {},
        children: [],
        last: at,
      };
      break;
    }
    case EventType.SUBAGENT_FINISHED:
    case EventType.SUBAGENT_ERROR:
      if (run && run.end === null) {
        run.end = at;
        run.outcome = e.type === EventType.SUBAGENT_FINISHED ? "success" : "error";
        for (const c of run.children) c.end ??= at;
      }
      break;
    case EventType.TOOL_CALL_START: {
      f.calls[e.toolCallId] = { name: e.toolCallName, args: "", sub, at };
      if (run) {
        if (child) child.toolCalls += 1;
        else {
          run.toolCalls += 1;
          run.tools[e.toolCallName] = (run.tools[e.toolCallName] ?? 0) + 1;
        }
      }
      break;
    }
    case EventType.TOOL_CALL_ARGS: {
      const call = f.calls[e.toolCallId];
      if (call) call.args += e.delta;
      if (run) {
        const c = run.children.find((x) => x.id === e.toolCallId);
        if (c && call) c.name = subagentName(call.args, c.name);
      }
      break;
    }
    case EventType.TOOL_CALL_RESULT: {
      const call = f.calls[e.toolCallId];
      if (run) {
        // The Agent call's result: its subagent is done.
        const c = run.children.find((x) => x.id === e.toolCallId);
        if (c) c.end ??= at;
      } else if (call && TICK_LANE[call.name]) {
        const args = parse(call.args);
        const res = parse(typeof e.content === "string" ? e.content : "");
        const flagged = res.blocked === true || res.passed === false || typeof res.error === "string";
        push(f.ticks, { role: TICK_LANE[call.name]!, name: call.name, at, task: str(args.task) ?? str(args.gate), flagged }, MAX_TICKS);
      }
      delete f.calls[e.toolCallId];
      break;
    }
    case EventType.TEXT_MESSAGE_START: {
      // The person's messages and the run agents' own text; a subagent's text stays on its row of the timeline.
      if (child) {
        f.open[e.messageId] = { item: null };
        break;
      }
      const meta = obj(obj(e.metadata).evo);
      const to = str(meta.role) as CrewRole | null;
      let item: Extract<ChatItem, { kind: "message" }> | null = null;
      if (e.role === "user" && !sub) item = { kind: "message", id: e.messageId, at, from: "person", name: e.name ?? "", to: to && CREW_ROLES.includes(to) ? to : null, text: "" };
      else if (e.role === "assistant" && run) {
        const role = roleOfHandle(f.state, run.handle);
        if (role) item = { kind: "message", id: e.messageId, at, from: role, name: e.name ?? run.handle, to: null, text: "" };
      }
      f.open[e.messageId] = { item };
      if (item) push(f.chat, item, MAX_CHAT);
      break;
    }
    case EventType.TEXT_MESSAGE_CONTENT: {
      const m = f.open[e.messageId]?.item;
      if (m) m.text += e.delta;
      break;
    }
    case EventType.TEXT_MESSAGE_END:
      delete f.open[e.messageId];
      break;
    case EventType.CUSTOM: {
      const v = obj(e.value);
      if (e.name === "evo.agent_plan") {
        const p = planProgress(v.entries);
        if (child) child.progress = p;
        else if (run) run.progress = p;
      } else if (e.name === "evo.usage" && run) run.usageUsd += typeof v.costUsd === "number" ? v.costUsd : 0;
      break;
    }
    default:
  }
  return f;
}

/** The row of the subagent an event of `run` belongs to, made on its first event. */
function childOf(f: CrewFold, run: RunSpan, parent: string, at: number): ChildSpan {
  let c = run.children.find((x) => x.id === parent);
  if (!c) {
    const call = f.calls[parent];
    c = { id: parent, name: call ? subagentName(call.args, call.name) : `subagent ${run.children.length + 1}`, start: call?.at ?? at, end: null, toolCalls: 0, progress: null };
    run.children.push(c);
    const role = roleOfHandle(f.state, run.handle);
    if (role) {
      const last = f.chat.at(-1);
      if (last?.kind === "subagents" && last.id === `subs-${run.id}`) last.count = run.children.length;
      else push(f.chat, { kind: "subagents", id: `subs-${run.id}`, at, role, count: run.children.length }, MAX_CHAT);
    }
  }
  return c;
}

/** The steps that ended take the status their task has now. */
function settle(f: CrewFold) {
  if (!f.state || !f.settling.length) return;
  for (const key of f.settling) {
    const span = lastOf(f.steps[key], (s) => s.end !== null && s.outcome === null);
    if (span) span.outcome = f.state.tasks[key]?.status ?? "stopped";
  }
  f.settling = [];
}

export function foldCrewEvents(events: Iterable<AGUIEvent>, f: CrewFold = emptyFold()): CrewFold {
  for (const e of events) foldCrewEvent(f, e);
  return f;
}

// ---- the timeline -----------------------------------------------------------------------------------------------

export type BarKind = "done" | "running" | "waiting" | "queued" | "failed" | "stopped";

export interface Bar {
  id: string;
  task: string;
  label: string;
  kind: BarKind;
  /** Left and width as a share of the timeline's width, 0 to 1. */
  left: number;
  width: number;
  progress: Progress;
  /** Has a time on the axis; a queued bar is placed in dependency order after the now line instead. */
  timed: boolean;
  start: number | null;
  end: number | null;
}

export interface ChildRow {
  id: string;
  name: string;
  kind: "running" | "done";
  left: number;
  width: number;
  progress: Progress;
  toolCalls: number;
}

export interface Lane {
  role: CrewRole;
  agent: AgentId;
  name: string;
  /** What the lane's agent does now, as the lane's second line says it. */
  status: LaneStatus;
  bars: Bar[];
  children: ChildRow[];
  ticks: { at: number; left: number; name: string; task: string | null; flagged: boolean }[];
}

export type LaneStatus =
  | { kind: "running"; task: string; progress: Progress }
  | { kind: "waiting"; task: string; reason: "person" | "task" }
  | { kind: "next"; task: string }
  | { kind: "checked"; count: number }
  | { kind: "stopped" }
  | { kind: "idle" };

export interface Timeline {
  start: number;
  end: number;
  /** The now line, 0 to 1. */
  now: number;
  /** The hours on the axis. */
  hours: { at: number; left: number }[];
  /** Where queued work starts: right of the now line. */
  upcoming: number | null;
  lanes: Lane[];
}

const HOUR = 3_600_000;

/** The hourly axis: from the hour of the first event to the hour after now, wider when work is queued. */
export function timelineWindow(first: number | null, last: number | null, now: number, queued: boolean): { start: number; end: number } {
  const from = Math.min(first ?? now, now);
  const start = Math.floor(from / HOUR) * HOUR;
  const to = Math.max(last ?? now, now);
  let end = Math.ceil((to + 1) / HOUR) * HOUR;
  // Room after the now line for what is queued: at least a quarter of the axis.
  if (queued && (end - now) / (end - start) < 0.25) end += HOUR * Math.max(1, Math.ceil((end - start) / HOUR / 3));
  return { start, end: Math.max(end, start + HOUR) };
}

/** How many unfinished tasks come before each pending task: its column in the queued zone. */
export function queueDepth(tasks: Record<string, TaskState>): Record<string, number> {
  const depth: Record<string, number> = {};
  const seen = new Set<string>();
  const visit = (k: string): number => {
    if (k in depth) return depth[k]!;
    const t = tasks[k];
    if (!t || t.status !== "pending" || seen.has(k)) return -1;
    seen.add(k);
    const d = Math.max(-1, ...t.dependsOn.map(visit)) + 1;
    depth[k] = d;
    return d;
  };
  for (const k of Object.keys(tasks)) visit(k);
  return depth;
}

const clamp = (n: number) => Math.min(1, Math.max(0, n));

/** The run of a task: the latest of its agent with its title. */
function runsOfTask(f: CrewFold, t: TaskState): RunSpan[] {
  const handle = f.state?.agents[t.role]?.handle;
  return Object.values(f.runs)
    .filter((r) => (r.hubRunId === t.hubRunId && t.hubRunId !== null) || (r.handle === handle && r.title === t.title))
    .sort((a, b) => a.start - b.start);
}

/** The timeline of the crew at `now`. */
export function crewTimeline(f: CrewFold, now: number): Timeline {
  const s = f.state;
  const tasks = s?.tasks ?? {};
  const depth = queueDepth(tasks);
  const queued = Object.keys(depth).length > 0;
  const { start, end } = timelineWindow(f.first, f.last, now, queued);
  const span = end - start;
  const x = (t: number) => clamp((t - start) / span);
  const nowX = x(now);
  const maxDepth = Math.max(0, ...Object.values(depth));
  const zone = 1 - nowX;
  const slot = zone / (maxDepth + 1);
  const hours: Timeline["hours"] = [];
  for (let h = start; h <= end; h += HOUR) hours.push({ at: h, left: x(h) });

  const lanes: Lane[] = CREW_ROLES.filter((r) => s?.agents[r]).map((role) => {
    const agent = s!.agents[role]!;
    const mine = (s?.order ?? Object.keys(tasks)).map((k) => tasks[k]!).filter((t) => t?.role === role);
    const bars: Bar[] = [];
    const children: ChildRow[] = [];
    for (const t of mine) {
      const spans = f.steps[t.key] ?? [];
      const runs = runsOfTask(f, t);
      spans.forEach((sp, i) => {
        const latest = i === spans.length - 1;
        const kind: BarKind =
          sp.end === null
            ? latest && (t.status === "running" || t.status === "dispatching")
              ? "running"
              : "stopped"
            : sp.outcome === "done"
              ? "done"
              : sp.outcome === "failed"
                ? "failed"
                : sp.outcome === "blocked"
                  ? "waiting"
                  : sp.outcome === "running" || sp.outcome === "dispatching"
                    ? "running"
                    : "stopped";
        const run = runs.filter((r) => r.start >= sp.start - 1000 && (sp.end === null || r.start <= sp.end)).at(-1);
        // A task blocked for a person waits from the end of its step until it is answered.
        const stop = kind === "running" ? now : kind === "waiting" && latest && t.status === "blocked" ? now : (sp.end ?? now);
        bars.push({
          id: `${t.key}-${i}`,
          task: t.key,
          label: t.title,
          kind: kind === "waiting" && !(latest && t.status === "blocked") ? "stopped" : kind,
          left: x(sp.start),
          width: Math.max(0.004, x(stop) - x(sp.start)),
          progress: kind === "running" ? (run?.progress ?? null) : null,
          timed: true,
          start: sp.start,
          end: kind === "running" || (kind === "waiting" && t.status === "blocked") ? null : sp.end,
        });
        if (run) {
          for (const c of run.children) {
            const cEnd = c.end ?? (run.end ?? now);
            children.push({
              id: `${run.id}-${c.id}`,
              name: c.name,
              kind: c.end === null && run.end === null ? "running" : "done",
              left: x(c.start),
              width: Math.max(0.004, x(cEnd) - x(c.start)),
              progress: c.progress,
              toolCalls: c.toolCalls,
            });
          }
        }
      });
      if (t.status === "blocked" && !spans.length) {
        // Held before it ever started (the angle gate): it waits from when the crew started.
        bars.push({ id: `${t.key}-held`, task: t.key, label: t.title, kind: "waiting", left: nowX, width: Math.max(0.004, slot * 0.9), progress: null, timed: false, start: null, end: null });
      }
      if (t.status === "pending" && t.key in depth) {
        const d = depth[t.key]!;
        const left = nowX + d * slot + slot * 0.04;
        bars.push({ id: `${t.key}-queued`, task: t.key, label: t.title, kind: waitsOnBlocked(tasks, t) ? "waiting" : "queued", left, width: Math.max(0.004, slot * 0.92), progress: null, timed: false, start: null, end: null });
      }
    }
    const ticks = f.ticks.filter((k) => k.role === role).map((k) => ({ at: k.at, left: x(k.at), name: k.name, task: k.task, flagged: k.flagged }));
    return { role, agent: ROLE_AGENT[role], name: agent.name, status: laneStatus(s!, role, f), bars, children, ticks };
  });
  return { start, end, now: nowX, hours, upcoming: queued ? nowX : null, lanes };
}

/** A pending task one of whose dependencies, near or far, waits on a person. */
function waitsOnBlocked(tasks: Record<string, TaskState>, t: TaskState, seen = new Set<string>()): boolean {
  for (const k of t.dependsOn) {
    const d = tasks[k];
    if (!d || seen.has(k)) continue;
    seen.add(k);
    if (d.status === "blocked" || (d.status === "pending" && waitsOnBlocked(tasks, d, seen))) return true;
  }
  return false;
}

/** What an agent does now, for its lane and the top of its panel. */
export function laneStatus(s: CrewState, role: CrewRole, f?: CrewFold): LaneStatus {
  const mine = s.order.map((k) => s.tasks[k]!).filter((t) => t?.role === role);
  const running = mine.find((t) => t.status === "running" || t.status === "dispatching");
  if (running) {
    const run = f ? runsOfTask(f, running).at(-1) : undefined;
    return { kind: "running", task: running.title, progress: run?.end === null ? run.progress : null };
  }
  const blocked = mine.find((t) => t.status === "blocked");
  if (blocked) return { kind: "waiting", task: blocked.title, reason: "person" };
  if (s.crew.status === "stopped" || s.crew.status === "failed") {
    if (mine.some((t) => t.status === "stopped" || t.status === "failed")) return { kind: "stopped" };
  }
  const pending = mine.find((t) => t.status === "pending");
  if (pending) {
    if (waitsOnBlocked(s.tasks, pending)) return { kind: "waiting", task: pending.title, reason: "task" };
    return { kind: "next", task: pending.title };
  }
  if (role === "compliance" && f) {
    const count = f.ticks.filter((k) => k.name === "dlp_inspect").length;
    if (count) return { kind: "checked", count };
  }
  return { kind: "idle" };
}

// ---- one agent ----------------------------------------------------------------------------------------------------

export interface CeilingAxis {
  axis: (typeof AXES)[number];
  /** "all", or what it allows; an empty list is a locked axis. */
  allow: string[] | "all";
}

export interface AgentDetail {
  role: CrewRole;
  agent: AgentId;
  name: string;
  handle: string;
  status: LaneStatus;
  /** The tools it called: the hub's trace of its ended runs, and the calls its running runs made so far. */
  tools: { name: string; calls: number; errors: number }[];
  /** Some ended run's trace is not in (yet): its calls count as the thread saw them, which can miss some. */
  toolsPartial: boolean;
  allowed: CeilingAxis[];
  locked: CeilingAxis[];
  subagents: { id: string; name: string; running: boolean; progress: Progress; toolCalls: number }[];
  toolCalls: number;
  costUsd: number;
  durationMs: number;
  tasks: { key: string; title: string; status: TaskState["status"] }[];
  notes: { id: string; from: string; text: string; at: number; delivered: "live" | "prompt" | null }[];
}

/** The panel of one agent at `now`. */
export function agentDetail(f: CrewFold, role: CrewRole, now: number): AgentDetail | null {
  const s = f.state;
  const a = s?.agents[role];
  if (!s || !a) return null;
  const runs = Object.values(f.runs).filter((r) => r.handle === a.handle);
  const traced = new Set(a.traced ?? []);
  const tools = new Map<string, { calls: number; errors: number }>();
  for (const [name, t] of Object.entries(a.tools ?? {})) tools.set(name, { ...t });
  // A run the hub has not traced yet counts with the calls the thread saw.
  for (const r of runs) {
    if (traced.has(r.hubRunId)) continue;
    for (const [name, n] of Object.entries(r.tools)) {
      const cur = tools.get(name) ?? { calls: 0, errors: 0 };
      cur.calls += n;
      tools.set(name, cur);
    }
    const subCalls = r.children.reduce((n, c) => n + c.toolCalls, 0);
    if (subCalls) {
      const cur = tools.get("subagents") ?? { calls: 0, errors: 0 };
      cur.calls += subCalls;
      tools.set("subagents", cur);
    }
  }
  const live = runs.filter((r) => r.end === null);
  const toolsPartial = runs.some((r) => r.end !== null && !traced.has(r.hubRunId));
  const ceiling: CeilingAxis[] = AXES.map((axis) => ({ axis, allow: a.ceiling[axis] ?? [] }));
  return {
    role,
    agent: ROLE_AGENT[role],
    name: a.name,
    handle: a.handle,
    status: laneStatus(s, role, f),
    tools: [...tools.entries()].map(([name, t]) => ({ name, ...t })).sort((x, y) => y.calls - x.calls || x.name.localeCompare(y.name)),
    allowed: ceiling.filter((c) => c.allow === "all" || c.allow.length > 0),
    locked: ceiling.filter((c) => c.allow !== "all" && c.allow.length === 0),
    subagents: runs.flatMap((r) => r.children.map((c) => ({ id: `${r.id}-${c.id}`, name: c.name, running: c.end === null && r.end === null, progress: c.progress, toolCalls: c.toolCalls }))),
    toolsPartial,
    toolCalls: [...tools.values()].reduce((n, t) => n + t.calls, 0),
    costUsd: round6(a.costUsd + live.reduce((n, r) => n + r.usageUsd, 0)),
    durationMs: a.durationMs + live.reduce((n, r) => n + Math.max(0, now - r.start), 0),
    tasks: s.order.map((k) => s.tasks[k]!).filter((t) => t?.role === role).map((t) => ({ key: t.key, title: t.title, status: t.status })),
    notes: (s.notes ?? []).filter((n) => n.to === role).map((n) => ({ id: n.id, from: n.from, text: n.text, at: n.at, delivered: n.delivered })),
  };
}

const round6 = (n: number) => Math.round(n * 1e6) / 1e6;

// ---- the crew as a whole ------------------------------------------------------------------------------------------

export interface CrewSummary {
  status: CrewState["crew"]["status"];
  working: number;
  waiting: number;
  stopReason: "cost_cap" | "budget" | null;
  spentUsd: number;
  /** Whether a run reported a cost: until one does, a spend of 0 is unknown. */
  costKnown: boolean;
  capUsd: number | null;
  /** Spent of the cap, 0 to 1; null without a cap. */
  share: number | null;
  interrupts: Interrupt[];
  /** What the toolbar's button does: start the first run, stop what runs or waits, resume after a stop or a failure
   * (none once the crew spent the campaign's cap: the runtime refuses that resume). */
  action: "start" | "stop" | "resume" | null;
}

export function crewSummary(s: CrewState | null): CrewSummary | null {
  if (!s) return null;
  const tasks = Object.values(s.tasks);
  const working = new Set(tasks.filter((t) => t.status === "running" || t.status === "dispatching").map((t) => t.role)).size;
  const waiting = s.interrupts.length;
  const cap = s.crew.capUsd ?? null;
  const spent = s.crew.spentUsd ?? 0;
  const st = s.crew.status;
  return {
    status: st,
    working,
    waiting,
    stopReason: s.crew.stopReason ?? null,
    spentUsd: spent,
    costKnown: Boolean(s.crew.costKnown) || spent > 0,
    capUsd: cap,
    share: cap ? clamp(spent / cap) : null,
    interrupts: s.interrupts,
    action: st === "idle" ? "start" : st === "running" || st === "waiting" ? "stop" : (st === "stopped" || st === "failed") && !(cap !== null && spent >= cap) ? "resume" : null,
  };
}

/** The crew agent a message is for: a leading @Handle of the design's agents names one; otherwise the Lead. */
export function addressOf(text: string, handles: readonly { id: AgentId; handle: string }[]): { to: CrewRole; text: string } {
  const m = text.match(/^\s*@([A-Za-z]+)\b[\s,:]*/);
  const hit = m ? handles.find((h) => h.handle.toLowerCase() === m[1]!.toLowerCase()) : undefined;
  if (!hit) return { to: "lead", text: text.trim() };
  return { to: AGENT_ROLE[hit.id], text: text.slice(m![0].length).trim() || text.trim() };
}
