import { EventType, type AGUIEvent, type Interrupt } from "@ag-ui/core";
import { applyPatch } from "../agui/patch";
import { CREATE_STEPS, FORMAT_KEYS, MAX_SCORE, PASS_MARK, type FormatKey, type StepKey } from "../create/flow";
import type { CrewRole } from "../crew/roles";
import type { CrewState } from "../crew/runtime";
import type { AgentId } from "../design/agents";
import { deskOf, type DeskState } from "./desk-state";

// A campaign thread as the desk draws it, folded from its AG-UI events one at a time. The C.R.E.A.T.E steps are STEP
// events: `create:<step>` when a person moves the thread to a step, and the crew's task steps, each in the phase of
// the flow it belongs to; either opens a divider ("STEP 4 OF 6, ANGLE") when the thread enters a new phase. Tool
// calls stay whole with their arguments and result, so the angle options and the scorecard render as cards in the
// chat (generative UI) and the rest as agent event lines. Pure, so the browser and the tests fold the same way.

export const CREATE_PREFIX = "create:";

export type ThreadItem =
  | { kind: "step"; id: string; step: StepKey; n: number; total: number }
  | { kind: "message"; id: string; role: "user" | "assistant" | "reasoning"; agent: AgentId; author: string | null; text: string }
  | {
      kind: "tool";
      id: string;
      name: string;
      agent: AgentId;
      args: unknown;
      result: unknown;
      done: boolean;
      failed: boolean;
      at: number | null;
    }
  | { kind: "task"; id: string; key: string; agent: AgentId; phase: "started" | "finished" }
  | { kind: "run"; id: string; outcome: "started" | "success" | "cancelled" | "interrupt" | "error"; message: string | null; interrupts: Interrupt[] };

export type ThreadState = Partial<CrewState> & { desk?: DeskState };

export interface ThreadView {
  seq: number;
  state: ThreadState | null;
  items: ThreadItem[];
  /** The C.R.E.A.T.E step of the last divider. */
  phase: StepKey | null;
  /** The agent of each hub run: subagentRunId to agent. */
  subagents: Record<string, AgentId>;
  /** Tool call id to its item's index, and text message id to its item's index. */
  index: Record<string, number>;
}

export function emptyThread(): ThreadView {
  return { seq: 0, state: null, items: [], phase: null, subagents: {}, index: {} };
}

const ROLE_AGENT: Record<CrewRole, AgentId> = {
  lead: "lead",
  brand_guardian: "brand",
  compliance: "compliance",
  copywriter: "copy",
  visual: "visual",
  producer: "producer",
};

export function agentOfRole(role: string | undefined): AgentId {
  return ROLE_AGENT[role as CrewRole] ?? "lead";
}

/** The agent each of the app's own checks speaks as. */
const TOOL_AGENT: Record<string, AgentId> = {
  plan_tasks: "lead",
  angle_gate: "lead",
  angle_options: "lead",
  angle_choice: "lead",
  angle_score: "lead",
  brain_check: "brand",
  dlp_inspect: "compliance",
  dlp_send: "compliance",
  approval_gate: "producer",
  signoff: "producer",
  artifact_version: "producer",
};

/** The C.R.E.A.T.E phase of a crew task: what the Lead's plan puts in each step of the flow. */
export function phaseOfTask(key: string): StepKey {
  if (key === "brief") return "context";
  if (key === "brand-review" || key === "compliance-review") return "research";
  if (key === "copy" || key === "key-message" || key.startsWith("design-brief-") || key.startsWith("visual-")) return "translate";
  return "execute";
}

export function stepNumber(step: StepKey): number {
  return CREATE_STEPS.findIndex((s) => s.key === step) + 1;
}

const parse = (s: string): unknown => {
  try {
    return JSON.parse(s);
  } catch {
    return s;
  }
};

function agentOfHandle(state: ThreadState | null, handle: string | undefined): AgentId {
  for (const a of Object.values(state?.agents ?? {})) if (a && a.handle === handle) return agentOfRole(a.role);
  const tail = handle?.split("-").pop();
  const byTail: Record<string, AgentId> = { lead: "lead", brand: "brand", guardian: "brand", compliance: "compliance", copywriter: "copy", copy: "copy", visual: "visual", producer: "producer" };
  return byTail[tail ?? ""] ?? "lead";
}

function divider(v: ThreadView, step: StepKey, id: string, forwardOnly: boolean) {
  if (v.phase === step) return;
  if (forwardOnly && v.phase && stepNumber(step) < stepNumber(v.phase)) return;
  v.phase = step;
  v.items.push({ kind: "step", id, step, n: stepNumber(step), total: CREATE_STEPS.length });
}

/** The view after one more event of the thread, the event numbered `seq`. The view given is not changed. */
export function reduceThread(prev: ThreadView, seq: number, e: AGUIEvent): ThreadView {
  const v: ThreadView = { ...prev, items: [...prev.items], subagents: { ...prev.subagents }, index: { ...prev.index }, seq: Math.max(prev.seq, seq) };
  const id = (part: string) => `${seq}-${part}`;
  const sub = (e as { subagentRunId?: string }).subagentRunId;
  const replace = (key: string, f: (it: ThreadItem) => ThreadItem) => {
    const i = v.index[key];
    if (i !== undefined) v.items[i] = f(v.items[i]!);
  };
  switch (e.type) {
    case EventType.STATE_SNAPSHOT:
      v.state = structuredClone(e.snapshot) as ThreadState;
      break;
    case EventType.STATE_DELTA:
      try {
        v.state = applyPatch(v.state ?? {}, e.delta);
      } catch {
        // a delta that does not apply waits for the next snapshot; the reconnect asks for one
      }
      break;
    case EventType.STEP_STARTED:
      if (e.stepName.startsWith(CREATE_PREFIX)) {
        const step = e.stepName.slice(CREATE_PREFIX.length) as StepKey;
        if (CREATE_STEPS.some((s) => s.key === step)) divider(v, step, id("step"), false);
      } else {
        divider(v, phaseOfTask(e.stepName), id("step"), true);
        const role = v.state?.tasks?.[e.stepName]?.role;
        v.items.push({ kind: "task", id: id("task"), key: e.stepName, agent: agentOfRole(role), phase: "started" });
      }
      break;
    case EventType.STEP_FINISHED:
      if (!e.stepName.startsWith(CREATE_PREFIX)) {
        const role = v.state?.tasks?.[e.stepName]?.role;
        v.items.push({ kind: "task", id: id("task"), key: e.stepName, agent: agentOfRole(role), phase: "finished" });
      }
      break;
    case EventType.SUBAGENT_STARTED:
      if (sub) v.subagents[sub] = agentOfHandle(v.state, e.name);
      break;
    case EventType.TEXT_MESSAGE_START: {
      const role = e.role === "user" ? "user" : "assistant";
      const agent = sub ? (v.subagents[sub] ?? "lead") : role === "assistant" ? agentOfHandle(v.state, e.name) : "lead";
      v.index[`m:${e.messageId}`] = v.items.length;
      v.items.push({ kind: "message", id: e.messageId, role, agent, author: role === "user" ? (e.name ?? null) : null, text: "" });
      break;
    }
    case EventType.TEXT_MESSAGE_CONTENT:
      replace(`m:${e.messageId}`, (it) => (it.kind === "message" ? { ...it, text: it.text + e.delta } : it));
      break;
    case EventType.REASONING_MESSAGE_START:
      v.index[`m:${e.messageId}`] = v.items.length;
      v.items.push({ kind: "message", id: e.messageId, role: "reasoning", agent: sub ? (v.subagents[sub] ?? "lead") : "lead", author: null, text: "" });
      break;
    case EventType.REASONING_MESSAGE_CONTENT:
      replace(`m:${e.messageId}`, (it) => (it.kind === "message" ? { ...it, text: it.text + e.delta } : it));
      break;
    case EventType.TOOL_CALL_START: {
      const agent = sub ? (v.subagents[sub] ?? "lead") : (TOOL_AGENT[e.toolCallName] ?? "lead");
      v.index[`t:${e.toolCallId}`] = v.items.length;
      v.items.push({ kind: "tool", id: e.toolCallId, name: e.toolCallName, agent, args: "", result: undefined, done: false, failed: false, at: e.timestamp ?? null });
      break;
    }
    case EventType.TOOL_CALL_ARGS:
      replace(`t:${e.toolCallId}`, (it) => (it.kind === "tool" ? { ...it, args: `${typeof it.args === "string" ? it.args : JSON.stringify(it.args)}${e.delta}` } : it));
      break;
    case EventType.TOOL_CALL_END:
      replace(`t:${e.toolCallId}`, (it) => (it.kind === "tool" && typeof it.args === "string" ? { ...it, args: it.args ? parse(it.args) : {} } : it));
      break;
    case EventType.TOOL_CALL_RESULT: {
      const failed = (e as { metadata?: { evo?: { status?: string } } }).metadata?.evo?.status === "failed";
      replace(`t:${e.toolCallId}`, (it) => (it.kind === "tool" ? { ...it, result: typeof e.content === "string" ? parse(e.content) : e.content, done: true, failed } : it));
      break;
    }
    case EventType.RUN_STARTED:
      v.items.push({ kind: "run", id: id("run"), outcome: "started", message: null, interrupts: [] });
      break;
    case EventType.RUN_FINISHED: {
      const outcome = (e as { outcome?: { type?: string; interrupts?: Interrupt[] } }).outcome;
      const type = outcome?.type === "interrupt" ? "interrupt" : outcome?.type === "cancelled" ? "cancelled" : "success";
      v.items.push({ kind: "run", id: id("run"), outcome: type, message: null, interrupts: outcome?.interrupts ?? [] });
      break;
    }
    case EventType.RUN_ERROR:
      v.items.push({ kind: "run", id: id("run"), outcome: "error", message: e.message, interrupts: [] });
      break;
    default:
  }
  return v;
}

/** Fold a list of stored events, in seq order. */
export function foldThread(events: { seq: number; event: AGUIEvent }[], from: ThreadView = emptyThread()): ThreadView {
  return events.reduce((v, e) => reduceThread(v, e.seq, e.event), from);
}

// ---- the points where the crew waits for a person ------------------------------------------------------------------

export interface SignoffSummary {
  status: "open" | "approved" | "returned";
  /** The key of the chain level the sign-off waits on. */
  next: string | null;
  /** That level's label, as the chain names it. */
  nextLabel?: string | null;
  /** The level waited on is the chain's last: its approval approves the campaign. */
  last?: boolean;
  /** The viewer may sign the next level now. */
  canSign: boolean;
  heads: number;
}

export type Waiting =
  | { kind: "gate"; total: number | null; passMark: number; maxScore: number; interruptId: string | null }
  | { kind: "angle_approval"; total: number; version: number; canSign: boolean }
  | { kind: "dlp_block"; interruptId: string; message: string; tasks: string[] }
  | { kind: "confirm_spend"; interruptId: string; message: string; tasks: string[] }
  | { kind: "approval"; interruptId: string; message: string; tasks: string[] }
  | { kind: "signoff"; next: NonNullable<SignoffSummary["next"]>; label: string; canSign: boolean };

/**
 * What waits for a person now, most urgent first: the 28/35 gate (a crew interrupt, or an angle not yet at the mark
 * once the thread has reached it), the approval of an angle at the mark, a prompt the DLP policy blocked, a model call waiting for confirmation, the crew's final approval, and the next level of
 * the sign-off once there are live versions to sign.
 */
export function waitingOf(input: {
  state: ThreadState | null;
  angleTotal: number | null;
  step: StepKey | null;
  signoff: SignoffSummary | null;
  /** The angle's approval: whether its current version is approved, and whether the viewer may sign it. */
  angle?: { approved: boolean; version: number; canSign: boolean };
}): Waiting[] {
  const out: Waiting[] = [];
  const interrupts = input.state?.interrupts ?? [];
  const tasks = input.state?.tasks ?? {};
  const blockedBy = (reason: string) =>
    Object.values(tasks)
      .filter((t) => t?.blocked?.reason === reason)
      .map((t) => t!.key);
  const gate = interrupts.find((i) => i.reason === "angle_gate");
  const reached = input.step !== null && stepNumber(input.step) >= stepNumber("angle");
  const under = input.angleTotal === null || input.angleTotal < PASS_MARK;
  if (gate || (reached && under)) {
    out.push({ kind: "gate", total: input.angleTotal, passMark: PASS_MARK, maxScore: MAX_SCORE, interruptId: gate?.id ?? null });
  }
  if (reached && !under && input.angle && !input.angle.approved) {
    out.push({ kind: "angle_approval", total: input.angleTotal!, version: input.angle.version, canSign: input.angle.canSign });
  }
  for (const i of interrupts.filter((x) => x.reason === "dlp_block")) out.push({ kind: "dlp_block", interruptId: i.id, message: i.message ?? "", tasks: blockedBy("dlp_block") });
  for (const i of interrupts.filter((x) => x.reason === "confirm_spend")) {
    out.push({ kind: "confirm_spend", interruptId: i.id, message: i.message ?? "", tasks: blockedBy("confirm_spend") });
  }
  for (const i of interrupts.filter((x) => x.reason === "approval")) {
    out.push({ kind: "approval", interruptId: i.id, message: i.message ?? "", tasks: Object.keys(tasks) });
  }
  const s = input.signoff;
  if (s && s.status === "open" && s.next && s.heads > 0) out.push({ kind: "signoff", next: s.next, label: s.nextLabel ?? s.next, canSign: s.canSign });
  return out;
}

export type Answer = { status: "resolved"; payload?: unknown } | { status: "cancelled" };

/**
 * The body of the run that answers the interrupt `id`. The runtime wants every pending interrupt answered at once: the
 * others are resolved too, which tries their held tasks again (a check that still fails holds them again), unless the
 * answer cancels, which stops the crew whatever else is pending.
 */
export function resumeBody(threadId: string, pending: Interrupt[], id: string, answer: Answer) {
  return {
    threadId,
    resume: pending.map((p) =>
      p.id === id
        ? { interruptId: p.id, ...answer }
        : answer.status === "cancelled"
          ? { interruptId: p.id, status: "cancelled" as const }
          : { interruptId: p.id, status: "resolved" as const },
    ),
  };
}

// ---- the masked prompt ---------------------------------------------------------------------------------------------

export type DiffPart = { op: "same" | "del" | "ins"; text: string };

const tokens = (s: string) => s.split(/(\s+)/).filter((t) => t !== "");

/**
 * What the DLP masking changed between the prompt as written and the prompt that leaves: words kept, words removed
 * and the placeholders put in, word by word. A very long prompt falls back to the whole text replaced.
 */
export function maskDiff(original: string, masked: string): DiffPart[] {
  if (original === masked) return original ? [{ op: "same", text: original }] : [];
  const a = tokens(original);
  const b = tokens(masked);
  const parts: DiffPart[] = [];
  const push = (op: DiffPart["op"], text: string) => {
    const last = parts[parts.length - 1];
    if (last && last.op === op) last.text += text;
    else parts.push({ op, text });
  };
  if (a.length * b.length > 4_000_000) {
    push("del", original);
    push("ins", masked);
    return parts;
  }
  // The longest common subsequence of the words, then a walk that lists what is kept, removed and added.
  const w = b.length + 1;
  const lcs = new Uint32Array((a.length + 1) * w);
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      lcs[i * w + j] = a[i] === b[j] ? lcs[(i + 1) * w + j + 1]! + 1 : Math.max(lcs[(i + 1) * w + j]!, lcs[i * w + j + 1]!);
    }
  }
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      push("same", a[i]!);
      i++;
      j++;
    } else if (lcs[(i + 1) * w + j]! >= lcs[i * w + j + 1]!) push("del", a[i++]!);
    else push("ins", b[j++]!);
  }
  while (i < a.length) push("del", a[i++]!);
  while (j < b.length) push("ins", b[j++]!);
  return parts;
}

// ---- provenance ----------------------------------------------------------------------------------------------------

export interface Provenance {
  version: number;
  agent: AgentId;
  /** `hub` or a connector id; null for a version a person wrote. */
  target: string | null;
  maskedBy: "compliance" | null;
  mode: string | null;
  approvedBy: string | null;
  run: number | null;
  author: string | null;
}

/** Where a version came from: the send that made it (a masked prompt, or a crew task's run), or who wrote it. */
export function provenanceOf(
  version: { id: string; version: number; format: string; createdBy?: string },
  state: ThreadState | null,
  people: Record<string, string>,
): Provenance {
  const desk = deskOf(state);
  const ref = desk.made[version.id];
  const author = version.createdBy ? (people[version.createdBy] ?? null) : null;
  const send = ref ? desk.sends.find((s) => s.ref === ref) : undefined;
  if (send) {
    return { version: version.version, agent: send.agent, target: send.target, maskedBy: send.mode === "off" ? null : "compliance", mode: send.mode, approvedBy: send.by, run: send.run, author };
  }
  return { version: version.version, agent: version.format === "pr" ? "copy" : "visual", target: null, maskedBy: null, mode: null, approvedBy: null, run: null, author };
}

/**
 * The masked prompt without the placeholders the masking put in ("[REDACTED:cif]"), for a send that leaves the
 * customer's details out altogether. The spaces and punctuation around each placeholder are tidied.
 */
export function dropMasked(masked: string): string {
  return masked
    .replace(/[ \t]*\[(?:REDACTED:[a-z_]+|[A-Z][A-Z0-9_]*)\]/g, "")
    .replace(/[ \t]+([,.;:!?])/g, "$1")
    .replace(/([,;:])(?=[,;:.!?])/g, "")
    .replace(/[ \t]{2,}/g, " ")
    .trim();
}

/** The deliverable format a crew task makes: its own, or PR copy for the copywriter's. */
export function taskFormat(task: { key: string; format?: string | null }): FormatKey {
  const f = task.format ?? (task.key.startsWith("visual-") ? task.key.slice(7) : "pr");
  return (FORMAT_KEYS as readonly string[]).includes(f) ? (f as FormatKey) : "pr";
}
