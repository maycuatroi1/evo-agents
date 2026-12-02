import { EventType } from "@ag-ui/core";
import { eq, inArray } from "drizzle-orm";
import type { Db } from "@/db/client";
import { members } from "@/db/schema";
import type { Emitted, ThreadRecord, ThreadStore } from "../agui/store";
import { ANGLE_CRITERIA, PASS_MARK, scoreTotal, type FormatKey, type StepKey } from "../create/flow";
import type { CrewInternal, CrewState } from "../crew/runtime";
import type { Inspection } from "../dlp-kinds";
import { MAX_SENDS, addressedAgent, agentForFormat, deskOf, type DeskState, type SendRecord } from "./desk-state";
import { CREATE_PREFIX, agentOfRole } from "./timeline";

// What the desk's routes add to the campaign thread: the step a person moves the thread to (a STEP event, which the
// desk draws as a divider), the angle options, choice and scorecard (tool calls the chat renders as cards), each
// masked prompt sent out and the version it made (the provenance of the artifact), and each signature. Everything is
// one write under the thread's lock, the way the crew runtime writes, and is best effort: the thread tells what
// happened, the tables stay the record.

type Thread = CrewState & { desk?: DeskState };
export type DeskStore = ThreadStore<Thread, CrewInternal>;
type Rec = ThreadRecord<Thread, CrewInternal>;

const now = () => Date.now();

/** One complete tool call of the desk, numbered from the thread's seq so its id is unique in the thread. */
export function deskTool(cur: { seq: number }, n: number, name: string, args: unknown, result: unknown): Emitted[] {
  const toolCallId = `desk-${name}-${cur.seq + 1}-${n}`;
  const timestamp = now();
  return [
    { event: { type: EventType.TOOL_CALL_START, toolCallId, toolCallName: name, timestamp } },
    { event: { type: EventType.TOOL_CALL_ARGS, toolCallId, delta: JSON.stringify(args), timestamp } },
    { event: { type: EventType.TOOL_CALL_END, toolCallId, timestamp } },
    { event: { type: EventType.TOOL_CALL_RESULT, messageId: `${toolCallId}-result`, toolCallId, content: JSON.stringify(result), role: "tool", timestamp } },
  ];
}

/** The STEP events of moving the thread to `step`: none when it stands there already. */
export function moveTo(desk: DeskState, step: StepKey): Emitted[] {
  if (desk.step === step) return [];
  const out: Emitted[] = [];
  if (desk.step) out.push({ event: { type: EventType.STEP_FINISHED, stepName: `${CREATE_PREFIX}${desk.step}`, timestamp: now() } });
  out.push({ event: { type: EventType.STEP_STARTED, stepName: `${CREATE_PREFIX}${step}`, timestamp: now() } });
  desk.step = step;
  return out;
}

export interface AngleOption {
  key: string;
  text: string;
  est?: number;
}

/** The angle options of an Angle payload, as the cards show them. */
export function angleOptions(payload: Record<string, unknown>): AngleOption[] {
  if (!Array.isArray(payload.options)) return [];
  return payload.options
    .map((o, i) => {
      const r = (o ?? {}) as Record<string, unknown>;
      const text = typeof r.text === "string" ? r.text.trim() : "";
      const est = typeof r.est === "number" && Number.isFinite(r.est) ? r.est : undefined;
      return { key: typeof r.key === "string" && r.key ? r.key.slice(0, 4) : String.fromCharCode(65 + i), text, ...(est !== undefined ? { est } : {}) };
    })
    .filter((o) => o.text);
}

/** The events of a saved step: the move to it, then what changed of the angle. */
export function stepSavedEvents(cur: Rec, desk: DeskState, step: StepKey, before: Record<string, unknown> | null, payload: Record<string, unknown>, by: string): Emitted[] {
  const out = moveTo(desk, step);
  let n = 0;
  if (step !== "angle") {
    out.push(...deskTool(cur, n++, "step_saved", { step }, { by }));
    return out;
  }
  const options = angleOptions(payload);
  if (JSON.stringify(options) !== JSON.stringify(angleOptions(before ?? {}))) {
    out.push(...deskTool(cur, n++, "angle_options", { options }, { count: options.length, by }));
  }
  const chosen = typeof payload.chosen === "string" ? payload.chosen : null;
  if (chosen && chosen !== before?.chosen) out.push(...deskTool(cur, n++, "angle_choice", { chosen }, { by }));
  const scores = (payload.scores ?? {}) as Record<string, unknown>;
  const total = scoreTotal(scores);
  if (total !== null && JSON.stringify(scores) !== JSON.stringify(before?.scores ?? null)) {
    const kept = Object.fromEntries(ANGLE_CRITERIA.map((c) => [c.key, scores[c.key]]));
    const notes = typeof payload.scoreNotes === "object" && payload.scoreNotes ? payload.scoreNotes : {};
    out.push(...deskTool(cur, n++, "angle_score", { scores: kept, notes, chosen }, { total, passed: total >= PASS_MARK, passMark: PASS_MARK, by }));
  }
  return out;
}

/** A send the DLP policy cleared: the masked text as the person's message, the send, and its record. */
export function sentEvents(
  cur: Rec,
  desk: DeskState,
  send: { step: StepKey; target: string; text: string; inspection: Inspection; by: string; run: number | null; format?: FormatKey },
): { events: Emitted[]; record: SendRecord } {
  const out = moveTo(desk, send.step);
  const messageId = `desk-msg-${cur.seq + 1}`;
  const timestamp = now();
  out.push(
    { event: { type: EventType.TEXT_MESSAGE_START, messageId, role: "user", name: send.by, timestamp } },
    { event: { type: EventType.TEXT_MESSAGE_CONTENT, messageId, delta: send.inspection.text || send.text, timestamp } },
    { event: { type: EventType.TEXT_MESSAGE_END, messageId, timestamp } },
  );
  const n = desk.sends.reduce((m, s) => Math.max(m, /^send-(\d+)$/.test(s.ref) ? Number(s.ref.slice(5)) : 0), 0) + 1;
  const record: SendRecord = {
    ref: `send-${n}`,
    at: timestamp,
    step: send.step,
    target: send.target,
    agent: addressedAgent(send.text, agentForFormat(send.format ?? "kv")),
    by: send.by,
    mode: send.inspection.mode,
    findings: send.inspection.findings,
    run: send.run,
  };
  desk.sends = [...desk.sends, record].slice(-MAX_SENDS);
  out.push(...deskTool(cur, 0, "dlp_send", { step: send.step, target: send.target, agent: record.agent }, { ref: record.ref, mode: record.mode, findings: record.findings, run: record.run, by: send.by }));
  return { events: out, record };
}

/** A send the DLP policy blocked: only the kinds found, never a value. */
export function blockedEvents(cur: Rec, step: StepKey, target: string, inspection: Inspection, by: string): Emitted[] {
  return deskTool(cur, 0, "dlp_send", { step, target }, { blocked: true, mode: inspection.mode, findings: inspection.findings, by });
}

/** A new version; `from` names the send or crew task it came from, whose record is the version's provenance. */
export function versionEvents(cur: Rec, desk: DeskState, v: { id: string; version: number; format: FormatKey; from: string | null; by: string }): Emitted[] {
  let ref: string | null = null;
  if (v.from?.startsWith("send-") && desk.sends.some((s) => s.ref === v.from)) ref = v.from;
  const taskKey = v.from?.startsWith("task-") ? v.from.slice(5) : null;
  const task = taskKey ? cur.state.tasks?.[taskKey] : undefined;
  if (task) {
    ref = `task-${task.key}-${task.attempts}`;
    const run = task.hubTaskId && /^\d+$/.test(task.hubTaskId) ? Number(task.hubTaskId) : null;
    const record: SendRecord = {
      ref,
      at: now(),
      step: "execute",
      target: "hub",
      agent: agentOfRole(task.role),
      by: (cur.state.crew?.runId && desk.runsBy[cur.state.crew.runId]) || v.by,
      mode: "checked",
      findings: [],
      run,
    };
    desk.sends = [...desk.sends.filter((s) => s.ref !== ref), record].slice(-MAX_SENDS);
  }
  if (ref) desk.made = { ...desk.made, [v.id]: ref };
  return [...moveTo(desk, "execute"), ...deskTool(cur, 0, "artifact_version", { format: v.format, version: v.version }, { by: v.by, from: ref })];
}

export function signoffEvents(cur: Rec, s: { tier: string; label?: string | null; decision: string; note?: string | null; by: string; status: string }): Emitted[] {
  return deskTool(cur, 0, "signoff", { tier: s.tier, ...(s.label ? { label: s.label } : {}), decision: s.decision }, { by: s.by, status: s.status, note: s.note ?? null });
}

/** One write of the desk to the thread: `fn` changes the desk part of the state and answers the events. */
export async function recordDesk(store: DeskStore, fn: (cur: Rec, desk: DeskState) => Emitted[]): Promise<void> {
  await store.write((cur) => {
    const desk = deskOf(cur.state);
    const events = fn(cur, desk);
    return { events, state: { ...cur.state, desk }, result: undefined };
  });
}

/** The same, never failing the route that made the change: the thread is told what happened when it can be. */
export async function recordSafely(store: () => Promise<DeskStore>, fn: (cur: Rec, desk: DeskState) => Emitted[]): Promise<void> {
  try {
    await recordDesk(await store(), fn);
  } catch (e) {
    console.warn("the desk could not write to the campaign thread:", e instanceof Error ? e.message : e);
  }
}

export async function displayName(db: Db, login: string): Promise<string> {
  const [m] = await db.select({ name: members.displayName }).from(members).where(eq(members.hubLogin, login));
  return m?.name ?? login;
}

/** The names of the people who signed, and the member id of the viewer: the sign-off screen lists signers in order and
 * knows whether the viewer signed this round already. */
export async function signers(db: Db, actorIds: string[], login: string): Promise<{ names: Record<string, string>; me: string | null }> {
  const [me] = await db.select({ id: members.id }).from(members).where(eq(members.hubLogin, login));
  const ids = [...new Set(actorIds)];
  const rows = ids.length ? await db.select({ id: members.id, name: members.displayName }).from(members).where(inArray(members.id, ids)) : [];
  return { names: Object.fromEntries(rows.map((r) => [r.id, r.name])), me: me?.id ?? null };
}
