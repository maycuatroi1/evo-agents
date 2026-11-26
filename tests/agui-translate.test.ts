import { EventType, type AGUIEvent } from "@ag-ui/core";
import { EventSchema } from "@ag-ui/core/schemas";
import { describe, expect, it } from "vitest";
import { messagesFrom } from "@/lib/agui/messages";
import { applyPatch, diff } from "@/lib/agui/patch";
import { endRun, freshTranslator, parentToolCallOf, subagentRunId, translate, type AcpEvent, type RunContext } from "@/lib/agui/translate";

// A hub run's ACP events, as GET .../runs/{id}/events gives them, translated to AG-UI 1.0 events.

const ctx: RunContext = { runId: 41, agent: "lumen-copywriter", title: "Crew: Write the copy" };
const at = "2026-11-20T10:00:00Z";
const run: AcpEvent[] = [
  { seq: 1, at, kind: "state", body: { from: "queued", to: "running", actor: "worker", reason: null } },
  { seq: 2, at, kind: "agent_thought_chunk", body: { content: { type: "text", text: "The angle is warmth. " } } },
  { seq: 3, at, kind: "agent_message_chunk", body: { content: { type: "text", text: "Here are " } } },
  { seq: 4, at, kind: "agent_message_chunk", body: { content: { type: "text", text: "three lines." } } },
  { seq: 5, at, kind: "tool_call", body: { toolCallId: "tc1", title: "Read brief.md", kind: "read", status: "pending", rawInput: { path: "brief.md" } } },
  { seq: 6, at, kind: "tool_call_update", body: { toolCallId: "tc1", status: "in_progress" } },
  { seq: 7, at, kind: "tool_call_update", body: { toolCallId: "tc1", status: "completed", content: [{ type: "content", content: { type: "text", text: "brief text" } }] } },
  { seq: 8, at, kind: "plan", body: { entries: [{ content: "draft", status: "completed", priority: "high" }] } },
  // As a Claude Code worker sends it (evo_agents/worker/runtimes/common.py::usage_update): tokens in `usage`, the
  // session's cost so far in `cost`.
  {
    seq: 9,
    at,
    kind: "usage_update",
    body: { model: "m-1", usage: { input_tokens: 1200, output_tokens: 300 }, cost: { amount: 0.042, currency: "USD" }, numTurns: 1, durationMs: 9000, session_id: "s-1" },
  },
  { seq: 10, at, kind: "user_message", body: { from: "mai", text: "shorter please" } },
  { seq: 11, at, kind: "agent_message_chunk", body: { content: { type: "text", text: "Shorter: Warm days." } } },
  { seq: 12, at, kind: "tool_call", body: { toolCallId: "tc2", title: "Search", kind: "fetch", status: "pending", rawInput: { q: "x" } } },
  { seq: 13, at, kind: "system", body: { line: "compacting" } },
  { seq: 14, at, kind: "output", body: { line: "raw thing" } },
  { seq: 15, at, kind: "something_new", body: { a: 1 } },
  { seq: 16, at, kind: "state", body: { from: "running", to: "done", actor: "worker", reason: null } },
];

function translateAll(events: AcpEvent[]) {
  const st = freshTranslator();
  return { st, out: events.flatMap((e) => translate(e, ctx, st)) };
}

/** What AG-UI's client verifier checks of a stream: messages and tool calls open before they move and close once. */
function wellFormed(events: AGUIEvent[]) {
  const open = new Set<string>();
  const tools = new Set<string>();
  const ended = new Set<string>();
  for (const e of events) {
    if (e.type === EventType.TEXT_MESSAGE_START) open.add(e.messageId);
    if (e.type === EventType.TEXT_MESSAGE_CONTENT) expect(open.has(e.messageId)).toBe(true);
    if (e.type === EventType.TEXT_MESSAGE_END) expect(open.delete(e.messageId)).toBe(true);
    if (e.type === EventType.TOOL_CALL_START) tools.add(e.toolCallId);
    if (e.type === EventType.TOOL_CALL_ARGS) expect(tools.has(e.toolCallId)).toBe(true);
    if (e.type === EventType.TOOL_CALL_END) {
      expect(tools.delete(e.toolCallId)).toBe(true);
      ended.add(e.toolCallId);
    }
    if (e.type === EventType.TOOL_CALL_RESULT) expect(ended.has(e.toolCallId)).toBe(true);
  }
  expect(open.size).toBe(0);
  expect(tools.size).toBe(0);
}

describe("ACP to AG-UI", () => {
  it("gives events AG-UI's own schema accepts, each of the run's subagent", () => {
    const { out } = translateAll(run);
    for (const e of out) {
      const parsed = EventSchema.safeParse(e);
      expect(parsed.success, `${e.type}: ${parsed.success ? "" : parsed.error.message}`).toBe(true);
      expect((e as { subagentRunId?: string }).subagentRunId).toBe(subagentRunId(41));
    }
    wellFormed(out);
  });

  it("maps each kind to its AG-UI events, in order", () => {
    const { out, st } = translateAll(run);
    const types = out.map((e) => e.type);
    expect(types[0]).toBe(EventType.SUBAGENT_STARTED);
    expect(types).toContain(EventType.REASONING_START);
    expect(types).toContain(EventType.REASONING_MESSAGE_CONTENT);
    expect(types.filter((t) => t === EventType.TEXT_MESSAGE_START)).toHaveLength(3);
    expect(types.filter((t) => t === EventType.TOOL_CALL_RESULT)).toHaveLength(2);
    expect(types.at(-1)).toBe(EventType.SUBAGENT_FINISHED);
    // Two chunks in a row are one message.
    const first = out.filter((e) => e.type === EventType.TEXT_MESSAGE_CONTENT && e.messageId === "hub-run-41-m3");
    expect(first.map((e) => (e as { delta: string }).delta)).toEqual(["Here are ", "three lines."]);
    // The tool call belongs to the message before it and carries its input.
    const start = out.find((e) => e.type === EventType.TOOL_CALL_START && e.toolCallId === "hub-run-41-tc1");
    expect(start).toMatchObject({ toolCallName: "Read brief.md", parentMessageId: "hub-run-41-m3" });
    expect(out.find((e) => e.type === EventType.TOOL_CALL_ARGS && e.toolCallId === "hub-run-41-tc1")).toMatchObject({ delta: '{"path":"brief.md"}' });
    expect(out.find((e) => e.type === EventType.TOOL_CALL_RESULT && e.toolCallId === "hub-run-41-tc1")).toMatchObject({ content: "brief text" });
    // A call the run never finished gets a result when the run ends.
    expect(out.find((e) => e.type === EventType.TOOL_CALL_RESULT && e.toolCallId === "hub-run-41-tc2")).toMatchObject({ content: expect.stringContaining("ended") });
    // What the spec has no event for is CUSTOM, a raw runtime event is RAW.
    expect(out.filter((e) => e.type === EventType.CUSTOM).map((e) => (e as { name: string }).name)).toEqual([
      "evo.run_state",
      "evo.tool_call_progress",
      "evo.agent_plan",
      "evo.usage",
      "evo.system",
      "evo.acp",
    ]);
    expect(out.find((e) => e.type === EventType.RAW)).toMatchObject({ source: "evo-hub", event: { line: "raw thing" } });
    expect(st.usage).toEqual({ inputTokens: 1200, outputTokens: 300, costUsd: 0.042, model: "m-1", costReported: true });
    expect(out[1]!.timestamp).toBe(Date.parse(at));
  });

  it("counts a session's running cost once and adds per-step costs, and says when no cost was reported", () => {
    const usage = (seq: number, body: Record<string, unknown>): AcpEvent => ({ seq, at, kind: "usage_update", body });
    const costs = (out: AGUIEvent[]) => out.filter((e) => e.type === EventType.CUSTOM && e.name === "evo.usage").map((e) => (e as { value: { costUsd: number } }).value.costUsd);
    // Claude Code: each turn's report carries the session's cost so far.
    const claude = translateAll([
      usage(1, { usage: { input_tokens: 10 }, cost: { amount: 0.1, currency: "USD" }, numTurns: 1, session_id: "s" }),
      usage(2, { usage: { input_tokens: 10 }, cost: { amount: 0.25, currency: "USD" }, numTurns: 2, session_id: "s" }),
    ]);
    expect(claude.st.usage.costUsd).toBe(0.25);
    expect(costs(claude.out)).toEqual([0.1, 0.15]);
    // opencode: each step's own cost, its tokens named input and output.
    const opencode = translateAll([
      usage(1, { usage: { input: 5, output: 2 }, cost: { amount: 0.1, currency: "USD" }, reason: "tool-calls" }),
      usage(2, { usage: { input: 5, output: 2 }, cost: { amount: 0.05, currency: "USD" } }),
    ]);
    expect(opencode.st.usage).toMatchObject({ inputTokens: 10, outputTokens: 4, costUsd: 0.15, costReported: true });
    // Codex reports tokens and no cost: that is not a cost of 0.
    const codex = translateAll([usage(1, { usage: { input_tokens: 5, output_tokens: 1 } })]);
    expect(codex.st.usage).toMatchObject({ costUsd: 0 });
    expect(codex.st.usage.costReported).toBeUndefined();
    expect(codex.out.find((e) => e.type === EventType.CUSTOM && e.name === "evo.usage")).toMatchObject({ value: { costReported: false } });
  });

  it("gives the same ids when the same events are translated again", () => {
    expect(translateAll(run).out).toEqual(translateAll(run).out);
  });

  it("carries on where another reader stopped: the translator's state round-trips through JSON", () => {
    const whole = translateAll(run).out;
    const st = freshTranslator();
    const a = run.slice(0, 7).flatMap((e) => translate(e, ctx, st));
    const resumed = JSON.parse(JSON.stringify(st));
    const b = run.slice(7).flatMap((e) => translate(e, ctx, resumed));
    expect([...a, ...b]).toEqual(whole);
  });

  it("ends a run once, with SUBAGENT_ERROR when it did not end done", () => {
    const st = freshTranslator();
    const out = [...translate(run[2]!, ctx, st), ...endRun(ctx, st, "cancelled", { message: "stopped" })];
    expect(out.at(-1)).toMatchObject({ type: EventType.SUBAGENT_ERROR, code: "cancelled", message: "stopped" });
    expect(out.at(-2)).toMatchObject({ type: EventType.TEXT_MESSAGE_END });
    expect(endRun(ctx, st, "failed")).toEqual([]);
    expect(translate(run[3]!, ctx, st)).toEqual([]);
    const failed = translateAll([run[0]!, { seq: 2, kind: "state", body: { from: "running", to: "failed", reason: "agent crashed" } }]).out;
    expect(failed.at(-1)).toMatchObject({ type: EventType.SUBAGENT_ERROR, code: "failed", message: "agent crashed" });
  });

  it("folds the events into the messages MESSAGES_SNAPSHOT sends", () => {
    const messages = messagesFrom(translateAll(run).out);
    const roles = messages.map((m) => m.role);
    expect(roles).toEqual(["reasoning", "assistant", "tool", "user", "assistant", "tool"]);
    const assistant = messages[1] as { content: string; toolCalls?: { id: string; function: { name: string; arguments: string } }[] };
    expect(assistant.content).toBe("Here are three lines.");
    expect(assistant.toolCalls?.[0]).toMatchObject({ id: "hub-run-41-tc1", function: { name: "Read brief.md", arguments: '{"path":"brief.md"}' } });
    expect(messages[2]).toMatchObject({ role: "tool", toolCallId: "hub-run-41-tc1", content: "brief text" });
  });
});

describe("state as JSON Patch", () => {
  it("diffs a state into the operations that rebuild it", () => {
    const before = { crew: { status: "idle", runs: 0 }, tasks: { a: { status: "pending" }, "b/c~d": { x: 1 } }, order: ["a"], gone: true };
    const after = { crew: { status: "running", runs: 1 }, tasks: { a: { status: "running" }, "b/c~d": { x: 2 } }, order: ["a", "b"], extra: null };
    const ops = diff(before, after);
    expect(applyPatch(structuredClone(before), ops)).toEqual(after);
    expect(ops).toContainEqual({ op: "replace", path: "/tasks/b~1c~0d/x", value: 2 });
    expect(ops).toContainEqual({ op: "remove", path: "/gone" });
    expect(diff(after, after)).toEqual([]);
  });

  it("applies every RFC 6902 operation", () => {
    const doc = { a: [1, 2], b: { c: 1 } };
    const out = applyPatch(structuredClone(doc), [
      { op: "add", path: "/a/1", value: 9 },
      { op: "add", path: "/a/-", value: 3 },
      { op: "copy", from: "/b", path: "/d" },
      { op: "move", from: "/b/c", path: "/e" },
      { op: "test", path: "/e", value: 1 },
    ]);
    expect(out).toEqual({ a: [1, 9, 2, 3], b: {}, d: { c: 1 }, e: 1 });
    expect(() => applyPatch(structuredClone(doc), [{ op: "test", path: "/b/c", value: 2 }])).toThrow();
  });
});

describe("a Claude Code subagent's events", () => {
  it("carry the Agent call that started them, as the run's events name it", () => {
    const st = freshTranslator();
    const meta = { _meta: { parentToolCallId: "agent-1" } };
    const out = [
      { seq: 1, at, kind: "tool_call", body: { toolCallId: "agent-1", title: "Agent", status: "pending", rawInput: { description: "Variant 1" } } },
      { seq: 2, at, kind: "agent_message_chunk", body: { content: { type: "text", text: "inside" }, ...meta } },
      { seq: 3, at, kind: "tool_call", body: { toolCallId: "g1", title: "Generate", status: "pending", ...meta } },
      { seq: 4, at, kind: "agent_message_chunk", body: { content: { type: "text", text: "outside" } } },
    ].flatMap((e) => translate(e, ctx, st));
    for (const e of out) expect(EventSchema.safeParse(e).success, e.type).toBe(true);
    const sub = subagentRunId(ctx.runId);
    const agentCall = out.find((e) => e.type === EventType.TOOL_CALL_START && e.toolCallName === "Agent")!;
    expect(parentToolCallOf(agentCall)).toBeNull();
    expect((agentCall as { toolCallId: string }).toolCallId).toBe(`${sub}-agent-1`);
    const inner = out.filter((e) => parentToolCallOf(e) === `${sub}-agent-1`).map((e) => e.type);
    expect(inner).toEqual([EventType.TEXT_MESSAGE_START, EventType.TEXT_MESSAGE_CONTENT, EventType.TOOL_CALL_START, EventType.TOOL_CALL_ARGS, EventType.TOOL_CALL_END]);
    expect(out.filter((e) => e.type === EventType.SUBAGENT_STARTED).every((e) => parentToolCallOf(e) === null)).toBe(true);
    const outside = out.find((e) => e.type === EventType.TEXT_MESSAGE_CONTENT && (e as { delta: string }).delta === "outside")!;
    expect(parentToolCallOf(outside)).toBeNull();
  });
});
