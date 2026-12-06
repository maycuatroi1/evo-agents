import type { RunMove } from "./log-model";
import {
  HANDBACK_STATES,
  HELD_STATES,
  isTerminalState,
  MESSAGE_STATES,
  type Run,
  type RunChat,
  type RunLease,
  type RunState,
  TAKEOVER_STATES,
} from "./queries";

// The stepper.

export const PHASES = ["queued", "leased", "running", "verifying", "review", "done"] as const;
export type Phase = (typeof PHASES)[number];

export type PhaseItem = {
  phase: Phase;
  status: "done" | "current" | "stopped" | "todo";
  at: string | null;
};

export type Stepper = {
  items: PhaseItem[];
  ended: Extract<RunState, "failed" | "lost" | "cancelled"> | null;
};

const PHASE_OF: Partial<Record<RunState, Phase>> = {
  queued: "queued",
  leased: "leased",
  running: "running",
  interactive: "running",
  // A plan run's agent waits for its owner's answer between turns, or was parked for want of one: still its running phase.
  waiting: "running",
  parked: "running",
  verifying: "verifying",
  review: "review",
  done: "done",
};

type StepperRun = Pick<Run, "state" | "approval" | "queued_at" | "leased_at" | "started_at" | "finished_at">;

function lastMoveTo(moves: readonly RunMove[], states: readonly RunState[]): RunMove | null {
  for (let index = moves.length - 1; index >= 0; index -= 1) {
    if (states.includes(moves[index].to)) return moves[index];
  }
  return null;
}

export function stepperModel(run: StepperRun, moves: readonly RunMove[]): Stepper {
  const phases = PHASES.filter((phase) => phase !== "review" || run.approval === "review" || run.state === "review");
  const firstRunning = moves.find((move) => move.to === "running" || move.to === "interactive") ?? null;
  const at: Record<Phase, string | null> = {
    queued: run.queued_at,
    leased: run.leased_at ?? lastMoveTo(moves, ["leased"])?.at ?? null,
    running: run.started_at ?? firstRunning?.at ?? null,
    verifying: lastMoveTo(moves, ["verifying"])?.at ?? null,
    review: lastMoveTo(moves, ["review"])?.at ?? null,
    done: run.state === "done" ? (run.finished_at ?? lastMoveTo(moves, ["done"])?.at ?? null) : null,
  };

  if (run.state === "done") {
    return { items: phases.map((phase) => ({ phase, status: "done", at: at[phase] })), ended: null };
  }
  if (isTerminalState(run.state)) {
    const final = lastMoveTo(moves, [run.state]);
    const from = final?.from ? PHASE_OF[final.from] : undefined;
    const stop: Phase = from ?? (run.started_at ? "running" : run.leased_at ? "leased" : "queued");
    const stopIndex = Math.max(phases.indexOf(stop), 0);
    return {
      items: phases.map((phase, index) => ({
        phase,
        status: index < stopIndex ? "done" : index === stopIndex ? "stopped" : "todo",
        at: index <= stopIndex ? at[phase] : null,
      })),
      ended: run.state as Stepper["ended"],
    };
  }
  const current = Math.max(phases.indexOf(PHASE_OF[run.state] ?? "queued"), 0);
  return {
    items: phases.map((phase, index) => ({
      phase,
      status: index < current ? "done" : index === current ? "current" : "todo",
      at: index <= current ? at[phase] : null,
    })),
    ended: null,
  };
}

// The timeline: the stepper with the time spent between its phases.

export type PhaseTone = "done" | "current" | "queued" | "waiting" | "review" | "success" | "failed" | "ended" | "todo";

export type TimelinePhase = {
  phase: Phase;
  status: PhaseItem["status"];
  tone: PhaseTone;
  at: string | null;
  gapMs: number | null;
  live: boolean;
  since: string | null;
  state: RunState | null;
};

export type Timeline = { phases: TimelinePhase[]; ended: Stepper["ended"] };

type TimelineRun = StepperRun & Pick<Run, "waiting_since" | "parked_at">;

const LIVE_PHASES = new Set<Phase>(["leased", "running", "verifying"]);

function gap(from: string | null, to: string | number | null): number | null {
  if (!from || to === null) return null;
  const end = typeof to === "number" ? to : Date.parse(to);
  const start = Date.parse(from);
  return Number.isNaN(start) || Number.isNaN(end) ? null : Math.max(0, end - start);
}

export function timelineModel(run: TimelineRun, moves: readonly RunMove[], now: number | null): Timeline {
  const stepper = stepperModel(run, moves);
  const ended = stepper.ended;
  const endedAt = ended ? (run.finished_at ?? lastMoveTo(moves, [run.state])?.at ?? null) : null;
  const since = run.state === "waiting" ? run.waiting_since : run.state === "parked" ? run.parked_at : null;
  const items = stepper.items;
  const phases = items.map((item, index): TimelinePhase => {
    const at = item.status === "stopped" ? (endedAt ?? item.at) : item.at;
    const next = items[index + 1];
    const nextAt = next ? (next.status === "stopped" ? (endedAt ?? next.at) : next.status === "todo" ? null : next.at) : null;
    let tone: PhaseTone = item.status === "done" ? "done" : item.status === "todo" ? "todo" : "current";
    let state: RunState | null = null;
    let gapMs = item.status === "done" || (next && next.status === "stopped") ? gap(at, nextAt) : null;
    let live = false;
    if (item.status === "done" && item.phase === "done") tone = "success";
    if (item.status === "stopped") {
      tone = ended === "failed" ? "failed" : "ended";
      state = ended;
    }
    if (item.status === "current") {
      if (run.state === "waiting" || run.state === "parked") {
        tone = "waiting";
        state = run.state;
      } else if (run.state === "interactive") {
        state = "interactive";
      } else if (item.phase === "queued") {
        tone = "queued";
      } else if (item.phase === "review") {
        tone = "review";
      }
      if (!LIVE_PHASES.has(item.phase) && tone === "current") tone = "queued";
      gapMs = gap(tone === "waiting" ? (since ?? at) : at, now);
      live = now !== null && gapMs !== null;
    }
    return { phase: item.phase, status: item.status, tone, at, gapMs, live, since: tone === "waiting" ? since : null, state };
  });
  return { phases, ended };
}

// The owner's controls.

export type Ask = "offer" | "asked" | "none";

export type RunControls = {
  owner: boolean;
  cancel: Ask;
  takeover: Ask;
  handback: Ask;
  approve: boolean;
  rerun: boolean;
  message: boolean;
  followUp: boolean;
};

const NO_CONTROLS: RunControls = {
  owner: false,
  cancel: "none",
  takeover: "none",
  handback: "none",
  approve: false,
  rerun: false,
  message: false,
  followUp: false,
};

export type RunViewer = { login: string; role: "reader" | "writer" | "admin" | null; admin: boolean };

type ControlRun = Pick<Run, "kind" | "state" | "dispatched_by" | "cancel_requested_at" | "takeover_requested_at" | "handback_requested_at"> &
  Partial<Pick<Run, "failure_cause" | "follow_up_run_id">>;

const FOLLOW_UP_KINDS = ["plan", "step", "author"];
const FOLLOW_UP_STATES = ["done", "failed"];
const NO_FOLLOW_UP_CAUSES = ["origin", "credentials", "missing_tool", "environment"];

function followsUp(run: ControlRun): boolean {
  return FOLLOW_UP_KINDS.includes(run.kind) && FOLLOW_UP_STATES.includes(run.state) && !NO_FOLLOW_UP_CAUSES.includes(run.failure_cause ?? "") && !run.follow_up_run_id;
}

export function runControls(run: ControlRun, viewer: RunViewer | null): RunControls {
  if (!viewer || viewer.login !== run.dispatched_by) return NO_CONTROLS;
  if (run.kind === "local") return { ...NO_CONTROLS, owner: true };
  const state = run.state;
  const writer = viewer.role === "writer" || viewer.role === "admin";
  const terminal = isTerminalState(state);
  const held = (HELD_STATES as readonly string[]).includes(state);
  return {
    owner: true,
    cancel: terminal ? "none" : held && run.cancel_requested_at ? "asked" : "offer",
    takeover: (TAKEOVER_STATES as readonly string[]).includes(state) ? (run.takeover_requested_at ? "asked" : "offer") : "none",
    handback: (HANDBACK_STATES as readonly string[]).includes(state) ? (run.handback_requested_at ? "asked" : "offer") : "none",
    approve: writer && state === "review",
    // A review run only the night shift queues; an author run is dispatched again, never rerun (409).
    rerun: writer && terminal && run.kind !== "plan" && run.kind !== "review" && run.kind !== "author",
    message: (MESSAGE_STATES as readonly string[]).includes(state) && !(held && run.cancel_requested_at),
    followUp: followsUp(run),
  };
}

// Facts.

export function utf8Bytes(text: string): number {
  return new TextEncoder().encode(text).length;
}

export function leaseSecondsLeft(run: Pick<Run, "state" | "lease_expires_at">, now: number | null): number | null {
  if (now === null || !run.lease_expires_at || !(HELD_STATES as readonly string[]).includes(run.state)) return null;
  return Math.max(0, Math.round((Date.parse(run.lease_expires_at) - now) / 1000));
}

export type LeaseState = "revoked" | "expired" | "out";

export function leaseState(lease: Pick<RunLease, "revoked_at" | "expires_at">, now: number): LeaseState {
  if (lease.revoked_at) return "revoked";
  if (lease.expires_at && Date.parse(lease.expires_at) <= now) return "expired";
  return "out";
}

export function leaseTargets(lease: Pick<RunLease, "kind" | "target">): string[] {
  if (lease.kind === "env") return [lease.target];
  return lease.target.split(/\s+/).filter(Boolean);
}

export type Diffstat = { files: number; insertions: number; deletions: number };

export function readDiffstat(value: unknown): Diffstat | null {
  if (typeof value !== "object" || value === null) return null;
  const record = value as Record<string, unknown>;
  const number = (key: string) => (typeof record[key] === "number" && Number.isFinite(record[key]) ? (record[key] as number) : null);
  const files = number("files");
  const insertions = number("insertions");
  const deletions = number("deletions");
  return files === null || insertions === null || deletions === null ? null : { files, insertions, deletions };
}

export type VerifyResult = { command: string; exitCode: number | null; durationMs: number | null };

export function readVerify(value: unknown): VerifyResult[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item): VerifyResult[] => {
    if (typeof item !== "object" || item === null) return [];
    const record = item as Record<string, unknown>;
    if (typeof record.command !== "string") return [];
    return [
      {
        command: record.command,
        exitCode: typeof record.exit_code === "number" ? record.exit_code : null,
        durationMs: typeof record.duration_ms === "number" ? record.duration_ms : null,
      },
    ];
  });
}

export function shortSha(sha: string): string {
  return sha.slice(0, 7);
}

// The chat of an author run.

type ChatState = Pick<RunChat, "status" | "state">;

export function chatReplyable(chat: ChatState, run?: Pick<Run, "id" | "finish_requested_at">, chatRunId?: number): boolean {
  if (chat.status === "ended") return false;
  return !(run && run.finish_requested_at && (chatRunId === undefined || chatRunId === run.id));
}

export function chatEndable(chat: ChatState, run: Pick<Run, "finish_requested_at">): boolean {
  return chat.status !== "ended" && chat.state !== "queued" && !run.finish_requested_at;
}

export type ChatDecisionSlots<D> = { after: Map<number, D[]>; last: D[] };

export function chatDecisionSlots<D extends { id: number; asked_at: string }>(
  messages: readonly { author: string; at: string }[],
  decisions: readonly D[],
): ChatDecisionSlots<D> {
  const ends = messages.flatMap((message, index) => (message.author === "agent" ? [{ index, at: Date.parse(message.at) }] : []));
  const slots: ChatDecisionSlots<D> = { after: new Map(), last: [] };
  const asked = [...decisions].sort((a, b) => Date.parse(a.asked_at) - Date.parse(b.asked_at) || a.id - b.id);
  for (const decision of asked) {
    const end = ends.find((message) => message.at >= Date.parse(decision.asked_at));
    if (end === undefined) slots.last.push(decision);
    else slots.after.set(end.index, [...(slots.after.get(end.index) ?? []), decision]);
  }
  return slots;
}
