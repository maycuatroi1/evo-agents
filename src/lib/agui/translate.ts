import { EventType, type AGUIEvent, type Interrupt } from "@ag-ui/core";

// The hub's run events (docs/workers.md, Event kinds: the ACP session/update kinds plus the hub's own) as AG-UI 1.0
// events. Each hub run of the crew is one subagent invocation of the thread's run: SUBAGENT_STARTED opens it, every
// event it produces carries its subagentRunId, and SUBAGENT_FINISHED or SUBAGENT_ERROR closes it. The translation is
// pure and incremental: its state goes in and out with each event, so a replica that reads the run later picks it up
// where another left off. Ids are made from the run and the event's seq, so translating an event again gives the same
// events.

export interface AcpEvent {
  seq: number;
  at?: string;
  kind: string;
  body: Record<string, unknown>;
}

export interface RunContext {
  /** The hub run's id. */
  runId: number;
  /** The crew agent whose run it is: its profile handle. */
  agent: string;
  /** What the run was asked to do, for SUBAGENT_STARTED. */
  title?: string;
}

export interface TranslatorState {
  started: boolean;
  ended: boolean;
  /** The text or reasoning message being streamed, closed by the next event of another kind. */
  open: { kind: "text" | "reasoning"; messageId: string } | null;
  /** The last assistant message, the parent of the tool calls after it. */
  lastMessageId: string | null;
  /** Tool calls started and not given a result yet. */
  tools: Record<string, { name: string }>;
  /** The run's usage from its usage_update events. `costUsd` is the cost they reported (deltas added, each session's
   * latest running total counted once); `costReported` says whether any reported a cost at all. */
  usage: { inputTokens: number; outputTokens: number; costUsd: number; model: string | null; costReported?: boolean };
  /** The latest running total of each session that reports its cost so far (Claude Code), by session id. */
  sessionCost?: Record<string, number>;
}

export const FINAL_RUN_STATES = ["done", "failed", "lost", "cancelled"] as const;
export type FinalRunState = (typeof FINAL_RUN_STATES)[number];
export const isFinal = (s: unknown): s is FinalRunState => FINAL_RUN_STATES.includes(s as FinalRunState);

export function freshTranslator(): TranslatorState {
  return { started: false, ended: false, open: null, lastMessageId: null, tools: {}, usage: { inputTokens: 0, outputTokens: 0, costUsd: 0, model: null } };
}

/** What one usage report adds to its run's cost, in USD; null when it reports no cost. Claude Code reports the
 * session's cost so far with its turn (the body names the session or carries `numTurns`), so the report adds its step
 * from the session's last total; opencode reports each step's own cost, which adds as it is. The hub's own ledger
 * (`spend` of GET .../runs/{id}) takes the run's share of a session the run went on in, and wins where it is read. */
function costStep(body: Record<string, unknown>, st: TranslatorState): number | null {
  const cost = obj(body.cost);
  const amount = typeof cost.amount === "number" && Number.isFinite(cost.amount) ? cost.amount : null;
  if (amount === null) return null;
  const total = typeof body.session_id === "string" || typeof body.numTurns === "number" || body.models !== undefined;
  if (!total) return amount;
  const key = typeof body.session_id === "string" ? body.session_id : "";
  const seen = (st.sessionCost ??= {});
  const before = seen[key] ?? 0;
  seen[key] = amount;
  // A total under the one before opens a process that started again from 0: all of it is new.
  return amount >= before ? amount - before : amount;
}

export const subagentRunId = (runId: number) => `hub-run-${runId}`;

const str = (v: unknown): string | undefined => (typeof v === "string" ? v : undefined);
const num = (v: unknown): number => (typeof v === "number" && Number.isFinite(v) ? v : 0);
const obj = (v: unknown): Record<string, unknown> => (typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : {});

/** The text of an ACP content block, or of an array of them: `{type:'text',text}` or `{type:'content',content:{...}}`. */
export function contentText(content: unknown): string {
  if (Array.isArray(content)) return content.map(contentText).filter(Boolean).join("\n");
  const c = obj(content);
  if (c.type === "text") return str(c.text) ?? "";
  if (c.type === "content") return contentText(c.content);
  if (c.type === "diff") return `diff ${str(c.path) ?? ""}`.trim();
  return Object.keys(c).length ? JSON.stringify(c) : "";
}

type Out = AGUIEvent[];

function close(st: TranslatorState, out: Out, sub: string) {
  if (!st.open) return;
  const { kind, messageId } = st.open;
  if (kind === "text") out.push({ type: EventType.TEXT_MESSAGE_END, messageId, subagentRunId: sub });
  else {
    out.push({ type: EventType.REASONING_MESSAGE_END, messageId, subagentRunId: sub });
    out.push({ type: EventType.REASONING_END, messageId, subagentRunId: sub });
  }
  st.open = null;
}

function start(ctx: RunContext, st: TranslatorState, out: Out) {
  if (st.started) return;
  st.started = true;
  out.push({
    type: EventType.SUBAGENT_STARTED,
    subagentRunId: subagentRunId(ctx.runId),
    name: ctx.agent,
    ...(ctx.title ? { description: ctx.title } : {}),
  });
}

/** SUBAGENT_STARTED for a run the runtime just dispatched, once: its first event then adds nothing. */
export function beginRun(ctx: RunContext, st: TranslatorState): Out {
  const out: Out = [];
  start(ctx, st, out);
  return out;
}

/** Close what is open and end the subagent, once: on the run's final `state` event, or when the runtime learns the
 * run ended from the hub's task answer. */
export function endRun(ctx: RunContext, st: TranslatorState, outcome: FinalRunState, detail?: { result?: unknown; message?: string }): Out {
  const out: Out = [];
  if (st.ended) return out;
  start(ctx, st, out);
  const sub = subagentRunId(ctx.runId);
  close(st, out, sub);
  for (const [toolCallId, t] of Object.entries(st.tools)) {
    out.push({
      type: EventType.TOOL_CALL_RESULT,
      messageId: `${sub}-unfinished-${toolCallId}`,
      toolCallId,
      content: `the run ended (${outcome}) before ${t.name} gave a result`,
      role: "tool",
      subagentRunId: sub,
    });
  }
  st.tools = {};
  st.ended = true;
  if (outcome === "done") {
    out.push({ type: EventType.SUBAGENT_FINISHED, subagentRunId: sub, outcome: { type: "success" }, ...(detail?.result !== undefined ? { result: detail.result } : {}) });
  } else {
    out.push({ type: EventType.SUBAGENT_ERROR, subagentRunId: sub, code: outcome, message: detail?.message ?? `the hub run ${ctx.runId} ended ${outcome}` });
  }
  return out;
}

/** One hub run event as AG-UI events. The state is changed in place and returned. */
export function translate(ev: AcpEvent, ctx: RunContext, st: TranslatorState): Out {
  const out: Out = [];
  if (st.ended) return out;
  const sub = subagentRunId(ctx.runId);
  const id = (part: string) => `${sub}-${part}${ev.seq}`;
  const timestamp = ev.at ? Date.parse(ev.at) : NaN;
  const body = ev.body;
  start(ctx, st, out);

  switch (ev.kind) {
    case "agent_message_chunk":
    case "agent_thought_chunk": {
      const kind = ev.kind === "agent_message_chunk" ? "text" : "reasoning";
      const delta = contentText(body.content);
      if (st.open && st.open.kind !== kind) close(st, out, sub);
      if (!st.open) {
        const messageId = id(kind === "text" ? "m" : "r");
        st.open = { kind, messageId };
        if (kind === "text") {
          out.push({ type: EventType.TEXT_MESSAGE_START, messageId, role: "assistant", name: ctx.agent, subagentRunId: sub });
          st.lastMessageId = messageId;
        } else {
          out.push({ type: EventType.REASONING_START, messageId, subagentRunId: sub });
          out.push({ type: EventType.REASONING_MESSAGE_START, messageId, role: "reasoning", subagentRunId: sub });
        }
      }
      const messageId = st.open.messageId;
      out.push(
        kind === "text"
          ? { type: EventType.TEXT_MESSAGE_CONTENT, messageId, delta, subagentRunId: sub }
          : { type: EventType.REASONING_MESSAGE_CONTENT, messageId, delta, subagentRunId: sub },
      );
      break;
    }

    case "tool_call": {
      close(st, out, sub);
      const toolCallId = `${sub}-${str(body.toolCallId) ?? `t${ev.seq}`}`;
      const name = str(body.title) || str(body.kind) || "tool";
      out.push({
        type: EventType.TOOL_CALL_START,
        toolCallId,
        toolCallName: name,
        ...(st.lastMessageId ? { parentMessageId: st.lastMessageId } : {}),
        subagentRunId: sub,
        ...(str(body.kind) ? { metadata: { evo: { kind: body.kind } } } : {}),
      });
      out.push({ type: EventType.TOOL_CALL_ARGS, toolCallId, delta: JSON.stringify(body.rawInput ?? {}), subagentRunId: sub });
      out.push({ type: EventType.TOOL_CALL_END, toolCallId, subagentRunId: sub });
      st.tools[toolCallId] = { name };
      if (body.status === "completed" || body.status === "failed") out.push(...result(ev, toolCallId, body, st, sub));
      break;
    }

    case "tool_call_update": {
      close(st, out, sub);
      const toolCallId = `${sub}-${str(body.toolCallId) ?? `t${ev.seq}`}`;
      if (!st.tools[toolCallId] && (body.status === "completed" || body.status === "failed")) {
        // An update of a call this translation never saw start, as when the run's log was cut: start it here so the
        // result has a call to belong to.
        const name = str(body.title) || "tool";
        out.push({ type: EventType.TOOL_CALL_START, toolCallId, toolCallName: name, subagentRunId: sub });
        out.push({ type: EventType.TOOL_CALL_END, toolCallId, subagentRunId: sub });
        st.tools[toolCallId] = { name };
      }
      if ((body.status === "completed" || body.status === "failed") && st.tools[toolCallId]) out.push(...result(ev, toolCallId, body, st, sub));
      else
        out.push({
          type: EventType.CUSTOM,
          name: "evo.tool_call_progress",
          value: { toolCallId, status: str(body.status) ?? null, text: contentText(body.content) },
          subagentRunId: sub,
        });
      break;
    }

    case "plan":
      close(st, out, sub);
      out.push({ type: EventType.CUSTOM, name: "evo.agent_plan", value: { agent: ctx.agent, entries: Array.isArray(body.entries) ? body.entries : [] }, subagentRunId: sub });
      break;

    case "usage_update": {
      // A worker's usage report (evo_agents/worker/runtimes/common.py::usage_update): `usage` holds the tokens and
      // `cost` is `{ amount, currency: "USD" }`, absent when the runtime reported none.
      const usage = obj(body.usage);
      const inputTokens = num(usage.input_tokens ?? usage.input);
      const outputTokens = num(usage.output_tokens ?? usage.output);
      const costUsd = costStep(body, st);
      st.usage.inputTokens += inputTokens;
      st.usage.outputTokens += outputTokens;
      if (costUsd !== null) {
        st.usage.costUsd = Math.round((st.usage.costUsd + costUsd) * 1e6) / 1e6;
        st.usage.costReported = true;
      }
      st.usage.model = str(body.model) ?? st.usage.model;
      out.push({
        type: EventType.CUSTOM,
        name: "evo.usage",
        value: { agent: ctx.agent, runId: ctx.runId, model: str(body.model) ?? null, inputTokens, outputTokens, costUsd: costUsd ?? 0, costReported: costUsd !== null },
        subagentRunId: sub,
      });
      break;
    }

    case "user_message": {
      close(st, out, sub);
      const messageId = id("u");
      out.push({ type: EventType.TEXT_MESSAGE_START, messageId, role: "user", ...(str(body.from) ? { name: str(body.from) } : {}), subagentRunId: sub });
      out.push({ type: EventType.TEXT_MESSAGE_CONTENT, messageId, delta: str(body.text) ?? "", subagentRunId: sub });
      out.push({ type: EventType.TEXT_MESSAGE_END, messageId, subagentRunId: sub });
      break;
    }

    case "state": {
      const to = str(body.to) ?? str(body.state);
      if (isFinal(to)) return [...out, ...endRun(ctx, st, to, { message: str(body.reason) })];
      out.push({ type: EventType.CUSTOM, name: "evo.run_state", value: { runId: ctx.runId, from: str(body.from) ?? null, to: to ?? null, actor: str(body.actor) ?? null }, subagentRunId: sub });
      break;
    }

    case "system":
      out.push({ type: EventType.CUSTOM, name: "evo.system", value: { text: str(body.line) ?? str(body.text) ?? contentText(body.content) }, subagentRunId: sub });
      break;

    case "output":
      // A runtime event no adapter recognised, kept raw by the worker: RAW is the spec's place for it.
      out.push({ type: EventType.RAW, event: body, source: "evo-hub", subagentRunId: sub });
      break;

    default:
      out.push({ type: EventType.CUSTOM, name: "evo.acp", value: { kind: ev.kind, body }, subagentRunId: sub });
  }
  if (Number.isFinite(timestamp)) for (const e of out) e.timestamp ??= timestamp;
  const parent = str(obj(body._meta)[PARENT_TOOL_CALL]);
  if (parent) {
    // An event of a Claude Code subagent names the Agent call that started it: the call's id as this run's events
    // carry it, so a reader puts the event on the subagent's row (src/lib/crew/timeline.ts).
    const parentToolCallId = `${sub}-${parent}`;
    for (const e of out) {
      // SUBAGENT_STARTED is the run's own; a message's end closes the message before this event, not this one.
      if (e.type === EventType.SUBAGENT_STARTED || e.type === EventType.TEXT_MESSAGE_END || e.type === EventType.REASONING_MESSAGE_END || e.type === EventType.REASONING_END) continue;
      const meta = obj(e.metadata);
      e.metadata = { ...meta, evo: { ...obj(meta.evo), parentToolCallId } };
    }
  }
  return out;
}

/** The key of a hub event body's `_meta` that names the Agent call whose subagent the event is of (docs/workers.md). */
export const PARENT_TOOL_CALL = "parentToolCallId";

/** The Agent call an AG-UI event of a hub run belongs to, as `translate` marks it; null for the run's main agent. */
export function parentToolCallOf(e: { metadata?: unknown }): string | null {
  return str(obj(obj(e.metadata).evo).parentToolCallId) ?? null;
}

function result(ev: AcpEvent, toolCallId: string, body: Record<string, unknown>, st: TranslatorState, sub: string): Out {
  delete st.tools[toolCallId];
  const failed = body.status === "failed";
  return [
    {
      type: EventType.TOOL_CALL_RESULT,
      messageId: `${sub}-tr${ev.seq}`,
      toolCallId,
      content: contentText(body.content ?? body.rawOutput),
      role: "tool",
      subagentRunId: sub,
      ...(failed ? { metadata: { evo: { status: "failed" } } } : {}),
    },
  ];
}

/** The interrupt a human answers, as RUN_FINISHED carries it: one per waiting point. */
export function interrupt(id: string, reason: string, message: string, toolCallId?: string, responseSchema?: Record<string, unknown>): Interrupt {
  return { id, reason, message, ...(toolCallId ? { toolCallId } : {}), ...(responseSchema ? { responseSchema } : {}) };
}
