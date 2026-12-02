import { EventType, type AGUIEvent } from "@ag-ui/core";
import { describe, expect, it } from "vitest";
import { AGENTS } from "@/lib/design/agents";
import { crewOf } from "@/lib/crew/profiles";
import { initialCrewState, type CrewState } from "@/lib/crew/runtime";
import { addressOf, agentDetail, crewSummary, crewTimeline, foldCrewEvent, foldCrewEvents, emptyFold, queueDepth, subagentName, timelineWindow } from "@/lib/crew/timeline";

// The crew screen's view of a thread, folded from AG-UI events as the runtime and the translation write them.

const MIN = 60_000;
const T0 = Date.parse("2026-11-20T09:10:00Z");
const crew = crewOf({ slug: "lumen", name: "Lumen" });

function base(): CrewState {
  const s = initialCrewState({ id: "c-1", title: "Spring", sop: "key-visual" }, crew);
  s.crew.capUsd = 10;
  return s;
}

const at = (m: number) => T0 + m * MIN;
const delta = (m: number, ops: { op: "replace" | "add"; path: string; value: unknown }[]): AGUIEvent => ({ type: EventType.STATE_DELTA, delta: ops, timestamp: at(m) });
const status = (key: string, value: string) => ({ op: "replace" as const, path: `/tasks/${key}/status`, value });
const appTool = (m: number, id: string, name: string, args: unknown, result: unknown): AGUIEvent[] => [
  { type: EventType.TOOL_CALL_START, toolCallId: id, toolCallName: name, timestamp: at(m) },
  { type: EventType.TOOL_CALL_ARGS, toolCallId: id, delta: JSON.stringify(args), timestamp: at(m) },
  { type: EventType.TOOL_CALL_END, toolCallId: id, timestamp: at(m) },
  { type: EventType.TOOL_CALL_RESULT, messageId: `${id}-r`, toolCallId: id, content: JSON.stringify(result), role: "tool", timestamp: at(m) },
];
const sub = (n: number) => `hub-run-${n}`;
const child = (n: number, call: string) => ({ evo: { parentToolCallId: `${sub(n)}-${call}` } });

/** A crew 60 minutes in: the brief done, the KV running with one subagent, the rest queued. */
function scenario(): AGUIEvent[] {
  const s = base();
  const kv = s.tasks["visual-kv"]!;
  return [
    { type: EventType.STATE_SNAPSHOT, snapshot: s, timestamp: at(0) },
    { type: EventType.RUN_STARTED, threadId: "t", runId: "run-1", timestamp: at(0) },
    delta(0, [{ op: "replace", path: "/crew/status", value: "running" }]),
    { type: EventType.STEP_STARTED, stepName: "brief", timestamp: at(1) },
    ...appTool(1, "app-brain_check-1", "brain_check", { task: "brief", of: "prompt" }, { passed: true }),
    ...appTool(1, "app-dlp_inspect-2", "dlp_inspect", { task: "brief" }, { mode: "redact", blocked: false, findings: [] }),
    { type: EventType.SUBAGENT_STARTED, subagentRunId: sub(1), name: "lumen-lead", description: s.tasks.brief!.title, timestamp: at(1) },
    delta(1, [status("brief", "running"), { op: "replace", path: "/tasks/brief/hubRunId", value: 1 }]),
    { type: EventType.TEXT_MESSAGE_START, messageId: "m1", role: "assistant", name: "lumen-lead", subagentRunId: sub(1), timestamp: at(5) },
    { type: EventType.TEXT_MESSAGE_CONTENT, messageId: "m1", delta: "The working brief.", subagentRunId: sub(1), timestamp: at(5) },
    { type: EventType.TEXT_MESSAGE_END, messageId: "m1", subagentRunId: sub(1), timestamp: at(5) },
    { type: EventType.SUBAGENT_FINISHED, subagentRunId: sub(1), outcome: { type: "success" }, timestamp: at(20) },
    { type: EventType.STEP_FINISHED, stepName: "brief", timestamp: at(20) },
    delta(20, [status("brief", "done"), { op: "replace", path: "/agents/lead/costUsd", value: 0.25 }, { op: "replace", path: "/agents/lead/durationMs", value: 19 * MIN }]),
    { type: EventType.STEP_STARTED, stepName: "visual-kv", timestamp: at(25) },
    { type: EventType.SUBAGENT_STARTED, subagentRunId: sub(2), name: "lumen-visual", description: kv.title, timestamp: at(25) },
    delta(25, [status("visual-kv", "running"), { op: "replace", path: "/tasks/visual-kv/hubRunId", value: 2 }]),
    {
      type: EventType.CUSTOM,
      name: "evo.agent_plan",
      value: { entries: [{ status: "completed" }, { status: "in_progress" }, { status: "pending" }, { status: "pending" }] },
      subagentRunId: sub(2),
      timestamp: at(26),
    },
    { type: EventType.TOOL_CALL_START, toolCallId: `${sub(2)}-a1`, toolCallName: "Agent", subagentRunId: sub(2), timestamp: at(30) },
    { type: EventType.TOOL_CALL_ARGS, toolCallId: `${sub(2)}-a1`, delta: JSON.stringify({ description: "Variant worker 1", prompt: "..." }), subagentRunId: sub(2), timestamp: at(30) },
    { type: EventType.TOOL_CALL_END, toolCallId: `${sub(2)}-a1`, subagentRunId: sub(2), timestamp: at(30) },
    { type: EventType.TOOL_CALL_START, toolCallId: `${sub(2)}-g1`, toolCallName: "Generate", subagentRunId: sub(2), metadata: child(2, "a1"), timestamp: at(31) },
    { type: EventType.TOOL_CALL_END, toolCallId: `${sub(2)}-g1`, subagentRunId: sub(2), metadata: child(2, "a1"), timestamp: at(31) },
    { type: EventType.CUSTOM, name: "evo.agent_plan", value: { entries: [{ status: "completed" }, { status: "pending" }] }, subagentRunId: sub(2), metadata: child(2, "a1"), timestamp: at(32) },
    { type: EventType.TEXT_MESSAGE_START, messageId: "m2", role: "assistant", subagentRunId: sub(2), metadata: child(2, "a1"), timestamp: at(33) },
    { type: EventType.TEXT_MESSAGE_CONTENT, messageId: "m2", delta: "a subagent's note", subagentRunId: sub(2), metadata: child(2, "a1"), timestamp: at(33) },
    { type: EventType.TEXT_MESSAGE_END, messageId: "m2", subagentRunId: sub(2), timestamp: at(33) },
    { type: EventType.CUSTOM, name: "evo.usage", value: { agent: "lumen-visual", runId: 2, costUsd: 0.3 }, subagentRunId: sub(2), timestamp: at(34) },
    delta(34, [{ op: "replace", path: "/crew/spentUsd", value: 0.55 }]),
  ];
}

describe("the crew timeline", () => {
  const now = at(60);

  it("lays the hours from the first event to past now, with room for queued work", () => {
    const tl = crewTimeline(foldCrewEvents(scenario()), now);
    expect(new Date(tl.start).toISOString()).toBe("2026-11-20T09:00:00.000Z");
    expect(tl.end).toBeGreaterThan(now);
    expect(tl.hours[0]!.left).toBe(0);
    expect(tl.hours.at(-1)!.left).toBe(1);
    expect(tl.now).toBeCloseTo((now - tl.start) / (tl.end - tl.start));
    expect((tl.end - now) / (tl.end - tl.start)).toBeGreaterThanOrEqual(0.25);
    expect(timelineWindow(null, null, at(0), false)).toEqual({ start: Date.parse("2026-11-20T09:00:00Z"), end: Date.parse("2026-11-20T10:00:00Z") });
  });

  it("draws each task as a bar: done, running with the plan's progress, queued after the now line in dependency order", () => {
    const tl = crewTimeline(foldCrewEvents(scenario()), now);
    const lane = (r: string) => tl.lanes.find((l) => l.role === r)!;
    expect(tl.lanes.map((l) => l.agent)).toEqual(["lead", "brand", "compliance", "copy", "visual", "producer"]);
    const brief = lane("lead").bars.find((b) => b.task === "brief")!;
    expect(brief).toMatchObject({ kind: "done", timed: true, start: at(1), end: at(20) });
    const kv = lane("visual").bars.find((b) => b.task === "visual-kv")!;
    expect(kv).toMatchObject({ kind: "running", progress: { done: 1, total: 4 }, end: null });
    // A running bar reaches the now line.
    expect(kv.left + kv.width).toBeCloseTo(tl.now);
    const brand = lane("brand_guardian").bars.find((b) => b.task === "brand-review")!;
    const copy = lane("copywriter").bars.find((b) => b.task === "copy")!;
    expect(brand).toMatchObject({ kind: "queued", timed: false, start: null });
    expect(brand.left).toBeGreaterThanOrEqual(tl.now);
    // The copy waits on the brand review: it comes after it.
    expect(copy.left).toBeGreaterThan(brand.left);
    expect(lane("visual").status).toEqual({ kind: "running", task: kv.label, progress: { done: 1, total: 4 } });
    expect(lane("brand_guardian").status).toMatchObject({ kind: "next", task: brand.label });
  });

  it("puts a subagent on a child row of its agent by its Agent call", () => {
    const tl = crewTimeline(foldCrewEvents(scenario()), now);
    const visual = tl.lanes.find((l) => l.role === "visual")!;
    expect(visual.children).toHaveLength(1);
    expect(visual.children[0]).toMatchObject({ name: "Variant worker 1", kind: "running", progress: { done: 1, total: 2 }, toolCalls: 1 });
    expect(tl.lanes.filter((l) => l.role !== "visual").every((l) => l.children.length === 0)).toBe(true);
  });

  it("marks the app's checks on the lanes of the agents that make them", () => {
    const tl = crewTimeline(foldCrewEvents(scenario()), now);
    expect(tl.lanes.find((l) => l.role === "compliance")!.ticks).toMatchObject([{ name: "dlp_inspect", task: "brief", flagged: false, at: at(1) }]);
    expect(tl.lanes.find((l) => l.role === "brand_guardian")!.ticks).toMatchObject([{ name: "brain_check", task: "brief" }]);
  });

  it("shows a task blocked for a person as waiting until now, and the work after it as waiting too", () => {
    const events = [
      ...scenario(),
      { type: EventType.STEP_STARTED, stepName: "brand-review", timestamp: at(40) } as AGUIEvent,
      ...appTool(40, "app-dlp_inspect-3", "dlp_inspect", { task: "brand-review" }, { mode: "block", blocked: true, findings: [{ kind: "card", count: 1 }] }),
      { type: EventType.STEP_FINISHED, stepName: "brand-review", timestamp: at(40) } as AGUIEvent,
      delta(40, [status("brand-review", "blocked")]),
    ];
    const tl = crewTimeline(foldCrewEvents(events), now);
    const brand = tl.lanes.find((l) => l.role === "brand_guardian")!;
    expect(brand.bars.find((b) => b.task === "brand-review")).toMatchObject({ kind: "waiting", start: at(40), end: null });
    expect(brand.status).toMatchObject({ kind: "waiting", reason: "person" });
    expect(tl.lanes.find((l) => l.role === "copywriter")!.bars.find((b) => b.task === "copy")!.kind).toBe("waiting");
    expect(tl.lanes.find((l) => l.role === "copywriter")!.status).toMatchObject({ kind: "waiting", reason: "task" });
    expect(tl.lanes.find((l) => l.role === "compliance")!.ticks.at(-1)).toMatchObject({ flagged: true });
  });

  it("orders pending tasks by how many unfinished tasks come before them", () => {
    const s = base();
    const d = queueDepth(s.tasks);
    expect(d.brief).toBe(0);
    expect(d["brand-review"]).toBe(1);
    // The key message comes after the brand review, and the copy after the key message.
    expect(d["key-message"]).toBe(2);
    expect(d.copy).toBe(3);
    s.tasks.brief!.status = "done";
    expect(queueDepth(s.tasks).brief).toBeUndefined();
    expect(queueDepth(s.tasks)["brand-review"]).toBe(0);
  });

  it("folds event by event to the same view as the whole log at once", () => {
    const f = emptyFold();
    for (const e of scenario()) foldCrewEvent(f, e);
    expect(crewTimeline(f, now)).toEqual(crewTimeline(foldCrewEvents(scenario()), now));
  });
});

describe("the Lead's conversation", () => {
  it("keeps the person's messages, the agents' own text and the handoffs, not a subagent's text", () => {
    const events: AGUIEvent[] = [
      ...scenario(),
      { type: EventType.TEXT_MESSAGE_START, messageId: "u1", role: "user", name: "linh", metadata: { evo: { to: "lumen-copywriter", role: "copywriter" } }, timestamp: at(50) },
      { type: EventType.TEXT_MESSAGE_CONTENT, messageId: "u1", delta: "Use the 24-month rate.", timestamp: at(50) },
      { type: EventType.TEXT_MESSAGE_END, messageId: "u1", timestamp: at(50) },
    ];
    const f = foldCrewEvents(events);
    const messages = f.chat.filter((c) => c.kind === "message");
    expect(messages).toEqual([
      { kind: "message", id: "m1", at: at(5), from: "lead", name: "lumen-lead", to: null, text: "The working brief." },
      { kind: "message", id: "u1", at: at(50), from: "person", name: "linh", to: "copywriter", text: "Use the 24-month rate." },
    ]);
    expect(f.chat.filter((c) => c.kind === "handoff").map((c) => (c as { task: string }).task)).toEqual(["brief", "visual-kv"]);
    expect(f.chat.find((c) => c.kind === "subagents")).toMatchObject({ role: "visual", count: 1 });
  });

  it("routes a message by its leading @handle, the Lead otherwise", () => {
    expect(addressOf("@Copywriter use the rate", AGENTS)).toEqual({ to: "copywriter", text: "use the rate" });
    expect(addressOf("@brandguardian, check it", AGENTS)).toEqual({ to: "brand_guardian", text: "check it" });
    expect(addressOf("plan it again", AGENTS)).toEqual({ to: "lead", text: "plan it again" });
    expect(addressOf("@Nobody hi", AGENTS)).toEqual({ to: "lead", text: "@Nobody hi" });
  });
});

describe("the selected agent", () => {
  const now = at(60);

  it("shows its work, tools, ceiling, subagents, tool calls, cost and time from the thread", () => {
    const f = foldCrewEvents(scenario());
    const v = agentDetail(f, "visual", now)!;
    expect(v).toMatchObject({ name: "Visual", handle: "lumen-visual", agent: "visual" });
    expect(v.status).toMatchObject({ kind: "running", progress: { done: 1, total: 4 } });
    expect(v.tools).toEqual([
      { name: "Agent", calls: 1, errors: 0 },
      { name: "subagents", calls: 1, errors: 0 },
    ]);
    expect(v.toolCalls).toBe(2);
    expect(v.subagents).toMatchObject([{ name: "Variant worker 1", running: true, progress: { done: 1, total: 2 } }]);
    // The live usage of its running run, and the time since that run started.
    expect(v.costUsd).toBe(0.3);
    expect(v.durationMs).toBe(35 * MIN);
    expect(v.allowed.map((a) => a.axis)).toEqual(["tool", "model", "runtime", "environment"]);
    expect(v.allowed.find((a) => a.axis === "tool")!.allow).toEqual(["read", "web"]);
    expect(v.locked.map((a) => a.axis)).toEqual(["credential", "skill", "worker", "project"]);
    const lead = agentDetail(f, "lead", now)!;
    expect(lead).toMatchObject({ costUsd: 0.25, durationMs: 19 * MIN, subagents: [] });
    expect(lead.tasks.find((t) => t.key === "brief")).toMatchObject({ status: "done" });
  });

  it("counts an ended run's tool calls from the hub's trace, not twice", () => {
    const events = [
      ...scenario(),
      delta(61, [
        { op: "add", path: "/agents/visual/tools", value: { Agent: { calls: 1, errors: 0 }, Generate: { calls: 4, errors: 1 } } },
        { op: "add", path: "/agents/visual/traced", value: [2] },
      ]),
    ];
    const v = agentDetail(foldCrewEvents(events), "visual", now)!;
    expect(v.tools).toEqual([
      { name: "Generate", calls: 4, errors: 1 },
      { name: "Agent", calls: 1, errors: 0 },
    ]);
    expect(v.toolCalls).toBe(5);
  });

  it("names a subagent from its Agent call", () => {
    expect(subagentName(JSON.stringify({ description: "Variant 2" }), "x")).toBe("Variant 2");
    expect(subagentName(JSON.stringify({ subagent_type: "researcher" }), "x")).toBe("researcher");
    expect(subagentName("not json", "fallback")).toBe("fallback");
  });
});

describe("the crew summary", () => {
  it("gives the status, the cost against the cap and what the button does", () => {
    const f = foldCrewEvents(scenario());
    expect(crewSummary(f.state)).toMatchObject({ status: "running", working: 1, spentUsd: 0.55, capUsd: 10, action: "stop" });
    expect(crewSummary(f.state)!.share).toBeCloseTo(0.055);
    const s = base();
    // Nothing reported yet: the spend is not known, not 0.
    expect(crewSummary(s)).toMatchObject({ action: "start", share: 0, costKnown: false });
    s.crew.status = "stopped";
    s.crew.spentUsd = 4;
    expect(crewSummary(s)).toMatchObject({ action: "resume", costKnown: true });
    // The cap bounds the campaign: once it is spent there is nothing to resume.
    s.crew.stopReason = "cost_cap";
    s.crew.spentUsd = 12;
    expect(crewSummary(s)).toMatchObject({ action: null, share: 1, stopReason: "cost_cap" });
    s.crew.capUsd = null;
    expect(crewSummary(s)).toMatchObject({ share: null, action: "resume" });
    s.crew.status = "done";
    expect(crewSummary(s)!.action).toBeNull();
  });
});
