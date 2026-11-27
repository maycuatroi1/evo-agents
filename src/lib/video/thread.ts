import { EventType, type AGUIEvent, type Message } from "@ag-ui/core";
import type { Emitted, ThreadStore } from "../agui/store";
import type { ToolLine } from "./agent";

// The Video screen's chat is part of the campaign's crew thread: what a person asks and what the crew answers are
// AG-UI text messages, the connector calls of the answer are its tool calls. The screen reads back the messages it
// wrote (ids start with "video-"); every other screen of the campaign sees them in the thread too. These writes carry
// no state, so the crew runtime's state is never touched. The Flow canvas writes its chat the same way, as "flow-".

export const VIDEO_PREFIX = "video-";
export const FLOW_PREFIX = "flow-";

export interface ChatItem {
  id: string;
  role: "user" | "agent";
  /** The person's name, or the agent id (visual, producer, compliance). */
  name: string;
  text: string;
  lines: ToolLine[];
}

export interface Exchange {
  user: { name: string; text: string } | null;
  agent: string;
  reply: string;
  lines: ToolLine[];
}

/** The events of one exchange, numbered from `n` so ids stay unique within the thread. */
export function exchangeEvents(x: Exchange, n: string, now: number, prefix = VIDEO_PREFIX): AGUIEvent[] {
  const out: AGUIEvent[] = [];
  const text = (messageId: string, role: "user" | "assistant", name: string, body: string) => {
    out.push({ type: EventType.TEXT_MESSAGE_START, messageId, role, name, timestamp: now });
    if (body) out.push({ type: EventType.TEXT_MESSAGE_CONTENT, messageId, delta: body, timestamp: now });
    out.push({ type: EventType.TEXT_MESSAGE_END, messageId, timestamp: now });
  };
  if (x.user) text(`${prefix}${n}-user`, "user", x.user.name, x.user.text);
  const reply = `${prefix}${n}-agent`;
  text(reply, "assistant", x.agent, x.reply);
  x.lines.forEach((l, i) => {
    const toolCallId = `${prefix}${n}-tool-${i + 1}`;
    const { result, tone, ms, ...args } = l;
    out.push({ type: EventType.TOOL_CALL_START, toolCallId, toolCallName: l.tool, parentMessageId: reply, timestamp: now });
    out.push({ type: EventType.TOOL_CALL_ARGS, toolCallId, delta: JSON.stringify(args), timestamp: now });
    out.push({ type: EventType.TOOL_CALL_END, toolCallId, timestamp: now });
    out.push({
      type: EventType.TOOL_CALL_RESULT,
      messageId: `${toolCallId}-result`,
      toolCallId,
      content: JSON.stringify({ result: result ?? null, tone: tone ?? null, ms: ms ?? null }),
      role: "tool",
      timestamp: now,
    });
  });
  return out;
}

/** Write one exchange to the thread, in one write under its lock. */
export async function postExchange<S, I>(store: ThreadStore<S, I>, x: Exchange, now = Date.now(), prefix = VIDEO_PREFIX): Promise<void> {
  await store.write((cur) => {
    const n = `${cur.seq + 1}`;
    const events: Emitted[] = exchangeEvents(x, n, now, prefix).map((event) => ({ event }));
    return { events, result: undefined };
  });
}

function json(s: string): Record<string, unknown> {
  try {
    const v: unknown = JSON.parse(s);
    return v && typeof v === "object" ? (v as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

const str = (v: unknown) => (typeof v === "string" ? v : undefined);

/** The Video chat (or the Flow chat, by its prefix) out of the thread's messages: its own messages, in order, with the tool lines folded in. */
export function videoChat(messages: Message[], limit = 200, prefix = VIDEO_PREFIX): ChatItem[] {
  const results = new Map<string, Record<string, unknown>>();
  for (const m of messages) if (m.role === "tool" && m.toolCallId.startsWith(prefix) && typeof m.content === "string") results.set(m.toolCallId, json(m.content));
  const out: ChatItem[] = [];
  for (const m of messages) {
    if (!m.id.startsWith(prefix)) continue;
    if (m.role === "user") {
      out.push({ id: m.id, role: "user", name: m.name ?? "", text: typeof m.content === "string" ? m.content : "", lines: [] });
    } else if (m.role === "assistant") {
      const lines: ToolLine[] = (m.toolCalls ?? []).map((c) => {
        const a = json(c.function.arguments);
        const r = results.get(c.id) ?? {};
        const tone = str(r.tone);
        return {
          agent: (str(a.agent) ?? "visual") as ToolLine["agent"],
          tool: c.function.name,
          summary: str(a.summary) ?? "",
          ...(str(r.result) ? { result: str(r.result) } : {}),
          ...(tone === "ok" || tone === "warn" || tone === "bad" ? { tone } : {}),
          ...(typeof r.ms === "number" ? { ms: r.ms } : {}),
        };
      });
      out.push({ id: m.id, role: "agent", name: m.name ?? "visual", text: m.content ?? "", lines });
    }
  }
  return out.slice(-limit);
}
