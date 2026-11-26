import { EventType, type AGUIEvent, type AssistantMessage, type Message } from "@ag-ui/core";

// The messages of a thread as MESSAGES_SNAPSHOT gives them, folded from its stored events: streamed text, reasoning,
// tool calls with their arguments and their results.

export function messagesFrom(events: Iterable<AGUIEvent>): Message[] {
  const out: Message[] = [];
  const byId = new Map<string, Message>();
  const callOwner = new Map<string, AssistantMessage>();
  const add = (m: Message) => {
    out.push(m);
    byId.set(m.id, m);
  };
  for (const e of events) {
    switch (e.type) {
      case EventType.TEXT_MESSAGE_START: {
        const role = e.role ?? "assistant";
        const base = { id: e.messageId, ...(e.name ? { name: e.name } : {}) };
        add({ ...base, role, content: "" } as Message);
        break;
      }
      case EventType.TEXT_MESSAGE_CONTENT: {
        const m = byId.get(e.messageId);
        if (m && "content" in m && typeof m.content === "string") m.content += e.delta;
        else if (m && m.role === "assistant") m.content = (m.content ?? "") + e.delta;
        break;
      }
      case EventType.REASONING_MESSAGE_START:
        add({ id: e.messageId, role: "reasoning", content: "" });
        break;
      case EventType.REASONING_MESSAGE_CONTENT: {
        const m = byId.get(e.messageId);
        if (m?.role === "reasoning") m.content += e.delta;
        break;
      }
      case EventType.TOOL_CALL_START: {
        let owner = e.parentMessageId ? byId.get(e.parentMessageId) : undefined;
        if (!owner || owner.role !== "assistant") {
          owner = { id: `${e.toolCallId}-call`, role: "assistant", toolCalls: [] };
          add(owner);
        }
        const a = owner as AssistantMessage;
        (a.toolCalls ??= []).push({ id: e.toolCallId, type: "function", function: { name: e.toolCallName, arguments: "" } });
        callOwner.set(e.toolCallId, a);
        break;
      }
      case EventType.TOOL_CALL_ARGS: {
        const call = callOwner.get(e.toolCallId)?.toolCalls?.find((c) => c.id === e.toolCallId);
        if (call) call.function.arguments += e.delta;
        break;
      }
      case EventType.TOOL_CALL_RESULT:
        add({ id: e.messageId, role: "tool", toolCallId: e.toolCallId, content: e.content });
        break;
      case EventType.MESSAGES_SNAPSHOT:
        out.length = 0;
        byId.clear();
        callOwner.clear();
        for (const m of structuredClone(e.messages)) add(m);
        break;
      default:
    }
  }
  return out;
}
