import { EventType, type AGUIEvent } from "@ag-ui/core";
import type { Translate } from "../i18n";
import type { KgClient } from "./client";
import { answerText, explore, type GraphView, type KgEvent } from "./explore";

// One question to the Graph agent as an AG-UI run, streamed over SSE: a tool call per kg call (its line in the kg
// event line comes with its result), the neighbourhood as a STATE_SNAPSHOT, then the answer as a text message. A
// kg_search can take about two seconds, so the events go out as each call ends rather than all at the end.

export const GRAPH_AGENT = "graph";

export interface AskInput {
  client: KgClient;
  index: Parameters<typeof explore>[2];
  question: string;
  focus?: string;
  t: Translate;
  spaceNames: Map<string, string>;
  runId: string;
  threadId?: string;
}

export function askRun(input: AskInput, emit: (event: AGUIEvent) => void): Promise<GraphView | null> {
  const { runId } = input;
  const threadId = input.threadId ?? "graph";
  const now = () => Date.now();
  emit({ type: EventType.RUN_STARTED, threadId, runId, timestamp: now() });
  const onStart = (id: string, tool: string, args: Record<string, unknown>) => {
    emit({ type: EventType.TOOL_CALL_START, toolCallId: `${runId}-${id}`, toolCallName: tool, timestamp: now() });
    emit({ type: EventType.TOOL_CALL_ARGS, toolCallId: `${runId}-${id}`, delta: JSON.stringify(args), timestamp: now() });
  };
  const onEvent = (e: KgEvent) => {
    const toolCallId = `${runId}-${e.id}`;
    if (e.tool === "access.filter") {
      emit({ type: EventType.CUSTOM, name: "kg.event", value: e, timestamp: now() });
      return;
    }
    emit({ type: EventType.TOOL_CALL_END, toolCallId, timestamp: now() });
    emit({
      type: EventType.TOOL_CALL_RESULT,
      messageId: `${toolCallId}-result`,
      toolCallId,
      role: "tool",
      content: JSON.stringify(e),
      timestamp: now(),
    });
  };
  return explore(input.client, input.question, input.index, { onStart, onEvent }, input.focus).then(
    (view) => {
      emit({ type: EventType.STATE_SNAPSHOT, snapshot: { graph: view }, timestamp: now() });
      const messageId = `${runId}-answer`;
      emit({ type: EventType.TEXT_MESSAGE_START, messageId, role: "assistant", name: GRAPH_AGENT, timestamp: now() });
      emit({ type: EventType.TEXT_MESSAGE_CONTENT, messageId, delta: answerText(view, input.t, input.spaceNames), timestamp: now() });
      emit({ type: EventType.TEXT_MESSAGE_END, messageId, timestamp: now() });
      emit({ type: EventType.RUN_FINISHED, threadId, runId, timestamp: now() });
      return view;
    },
    (e: unknown) => {
      emit({ type: EventType.RUN_ERROR, message: e instanceof Error ? e.message : "the graph did not answer", timestamp: now() });
      return null;
    },
  );
}

/** askRun as a stream of SSE frames. */
export function askStream(input: AskInput): ReadableStream<Uint8Array> {
  const enc = new TextEncoder();
  let seq = 0;
  return new ReadableStream<Uint8Array>({
    async start(controller) {
      let open = true;
      const emit = (event: AGUIEvent) => {
        if (!open) return;
        try {
          controller.enqueue(enc.encode(`id: ${++seq}\ndata: ${JSON.stringify(event)}\n\n`));
        } catch {
          open = false;
        }
      };
      await askRun(input, emit);
      if (open) controller.close();
    },
  });
}
