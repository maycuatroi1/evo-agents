import { EventType, type AGUIEvent } from "@ag-ui/core";
import { EventSchema } from "@ag-ui/core/schemas";
import { beforeEach, describe, expect, it } from "vitest";
import { eventsOf, type ThreadRecord, type ThreadStore } from "@/lib/agui/store";
import { GATES, type GateResult } from "@/lib/review/gates";
import { redoAnswer } from "@/lib/review/redo";
import { planCampaign, validatePlan, readyTasks, downstream } from "@/lib/crew/plan";
import { crewOf, profilePatch, syncCrew } from "@/lib/crew/profiles";
import { CrewPresetSchema } from "@/lib/crew/roles";
import { CrewRuntime, TRACE_TRIES, initialCrewInternal, initialCrewState, spentOf, type CampaignFacts, type CrewInternal, type CrewState } from "@/lib/crew/runtime";
import { freshTranslator } from "@/lib/agui/translate";
import { agentDetail, crewSummary, crewTimeline, foldCrewEvents } from "@/lib/crew/timeline";

// The crew runtime against a thread in memory and a hub that is a fake: no request leaves the test.

function memStore(state: CrewState, internal: CrewInternal) {
  let rec: ThreadRecord<CrewState, CrewInternal> = { id: "thread-1", seq: 0, state, internal };
  const log: AGUIEvent[] = [];
  const store: ThreadStore<CrewState, CrewInternal> = {
    async read() {
      return structuredClone(rec);
    },
    async write(fn) {
      await Promise.resolve();
      const cur = structuredClone(rec);
      const change = fn(cur);
      const events = eventsOf(rec.state, change.state, change.events);
      for (const e of events) log.push(e.event);
      rec = { id: rec.id, seq: rec.seq + events.length, state: change.state ?? rec.state, internal: change.internal ?? rec.internal };
      return change.result;
    },
  };
  return { store, log, state: () => rec.state };
}

interface FakeRun {
  id: number;
  task: number;
  body: Record<string, unknown>;
  state: string;
  output: string | null;
  events: { seq: number; at: string; kind: string; body: Record<string, unknown> }[];
  /** The hub's ledger of what the run spent (Run `spend.cost_usd`); null before its first usage report. */
  spendUsd: number | null;
}

/** The hub's routes the crew calls, in memory. */
class FakeHub {
  calls: { method: string; path: string; body: unknown }[] = [];
  runs = new Map<number, FakeRun>();
  inFlight = 0;
  maxInFlight = 0;
  next = 1;
  block = (text: string) => text.includes("BLOCK-ME");
  hold: Promise<void> | null = null;
  pageSize = Infinity; // events of one page of GET .../events
  /** The hub takes a message for a run only while it is queued or held: here, when this says so. */
  takesMessages = false;
  /** How many more GET .../tool-stats answer 503. */
  traceFailures = 0;

  call = async (path: string, init: RequestInit): Promise<Response> => {
    const method = init.method ?? "GET";
    const body = typeof init.body === "string" && init.body ? JSON.parse(init.body) : undefined;
    this.calls.push({ method, path, body });
    const p = "/v1/projects/lumen-studio";
    if (method === "POST" && path === `${p}/dlp/inspect`) {
      const text = body.text as string;
      if (this.block(text)) return Response.json({ mode: "block", blocked: true, text: "", findings: [{ kind: "card", count: 1 }] });
      return Response.json({ mode: "redact", blocked: false, text: text.replace(/4111 1111 1111 1111/g, "[card]"), findings: [] });
    }
    if (method === "POST" && path === `${p}/task-runs`) {
      this.inFlight += 1;
      this.maxInFlight = Math.max(this.maxInFlight, this.inFlight);
      await this.hold;
      await new Promise((r) => setTimeout(r, 5));
      this.inFlight -= 1;
      const id = this.next++;
      const run: FakeRun = { id, task: 800 + id, body, state: "running", output: null, spendUsd: null, events: [{ seq: 1, at: "2026-11-20T10:00:00Z", kind: "state", body: { from: "queued", to: "running" } }] };
      this.runs.set(id, run);
      return Response.json({ task_id: run.task, run_id: id, attempt: 1, state: "queued", output: null });
    }
    let m = path.match(/^\/v1\/projects\/lumen-studio\/task-runs\/(\d+)$/);
    if (m) {
      // The task's latest attempt: a run the worker lost is followed by the next one (see retry).
      const run = [...this.runs.values()].filter((r) => r.task === Number(m![1])).at(-1)!;
      return Response.json({ task_id: run.task, run_id: run.id, attempt: 1, state: run.state, output: run.output });
    }
    m = path.match(/^\/v1\/projects\/lumen-studio\/runs\/(\d+)\/events\?after=(\d+)$/);
    if (m) {
      const run = this.runs.get(Number(m[1]))!;
      const after = run.events.filter((e) => e.seq > Number(m![2]));
      const events = after.slice(0, this.pageSize);
      return Response.json({ run_id: run.id, state: run.state, last_seq: run.events.length, events, more: after.length > events.length });
    }
    m = path.match(/^\/v1\/projects\/lumen-studio\/runs\/(\d+)\/cancel$/);
    if (m && method === "POST") {
      const run = this.runs.get(Number(m[1]))!;
      if (run.state !== "running") return Response.json({ error: "ended" }, { status: 409 });
      run.state = "cancelled";
      run.events.push({ seq: run.events.length + 1, at: "2026-11-20T10:05:00Z", kind: "state", body: { from: "running", to: "cancelled" } });
      return Response.json({ ok: true });
    }
    m = path.match(/^\/v1\/projects\/lumen-studio\/runs\/(\d+)\/tool-stats$/);
    if (m) {
      if (this.traceFailures > 0) {
        this.traceFailures -= 1;
        return Response.json({ error: "unavailable" }, { status: 503 });
      }
      const run = this.runs.get(Number(m[1]))!;
      const ended = run.state !== "running";
      return Response.json({ run_id: run.id, tools: ended ? [{ "gen_ai.tool.name": "Read", calls: 3, errors: 1, duration_ms: 40 }] : [] });
    }
    m = path.match(/^\/v1\/projects\/lumen-studio\/runs\/(\d+)\/messages$/);
    if (m && method === "POST") {
      if (!this.takesMessages) return Response.json({ error: "the run is not queued or held" }, { status: 409 });
      return Response.json({ ok: true }, { status: 201 });
    }
    m = path.match(/^\/v1\/projects\/lumen-studio\/runs\/(\d+)$/);
    if (m) {
      // GET /v1/projects/{p}/runs/{id}: `spend` is the hub's ledger (runs/models/spend.py RunSpend), up to date while
      // the run goes on; `usage` is what the worker reported with the run's end.
      const run = this.runs.get(Number(m[1]))!;
      const ended = run.state !== "running";
      return Response.json({
        id: run.id,
        state: run.state,
        usage: ended ? { input_tokens: 1000, output_tokens: 200 } : null,
        spend: run.spendUsd === null ? null : { cost_usd: run.spendUsd, reported_usd: run.spendUsd, estimated_usd: null, models: [], sessions: 1 },
        started_at: "2026-11-20T10:00:00Z",
        finished_at: ended ? "2026-11-20T10:01:30Z" : null,
      });
    }
    return Response.json({ error: "no route" }, { status: 404 });
  };

  /** The agent of a run answers and the run ends. */
  finish(id: number, output = `output of run ${id}`, state = "done") {
    const run = this.runs.get(id)!;
    const n = run.events.length;
    run.events.push(
      { seq: n + 1, at: "2026-11-20T10:01:00Z", kind: "agent_message_chunk", body: { content: { type: "text", text: output } } },
      { seq: n + 2, at: "2026-11-20T10:01:30Z", kind: "state", body: { from: "running", to: state } },
    );
    run.state = state;
    run.output = state === "done" ? output : null;
    run.spendUsd ??= 0.25;
  }

  /** The worker lost run `id`: the hub queues the task's next attempt as a new run. */
  retry(id: number): FakeRun {
    const lost = this.runs.get(id)!;
    const next: FakeRun = { ...lost, id: this.next++, state: "running", output: null, spendUsd: null, events: [{ seq: 1, at: "2026-11-20T10:02:00Z", kind: "state", body: { from: "queued", to: "running" } }] };
    this.runs.set(next.id, next);
    return next;
  }

  running(): FakeRun[] {
    return [...this.runs.values()].filter((r) => r.state === "running");
  }

  dispatchedTasks(): string[] {
    return this.calls.filter((c) => c.method === "POST" && c.path.endsWith("/task-runs")).map((c) => (c.body as { input: { task: string } }).input.task);
  }
}

const crew = crewOf({ slug: "lumen", name: "Lumen" });
const passing: GateResult[] = GATES.map((g) => ({ key: g.key, label: g.label, passed: true, detail: "ok" }));

function setup(opts: { angle?: number | null; sop?: string; brief?: string; capUsd?: number } = {}) {
  const hub = new FakeHub();
  const facts = {
    angle: (opts.angle === undefined ? 31 : opts.angle) as number | null,
    brief: opts.brief ?? "Context: spring launch. Card 4111 1111 1111 1111 in the notes.",
  };
  const campaignFacts: CampaignFacts = {
    angleTotal: async () => facts.angle,
    brief: async () => facts.brief,
    brain: async () => ({ banned: [{ term: "cheap" }], standards: [] }),
    gates: async () => passing,
  };
  const mem = memStore(initialCrewState({ id: "c-1", title: "Spring", sop: opts.sop ?? "key-visual" }, crew), initialCrewInternal());
  let n = 0;
  const runtime = new CrewRuntime({ store: mem.store, hub: hub.call, project: "lumen-studio", crew, capUsd: opts.capUsd, facts: campaignFacts, now: () => 1_700_000_000_000, newRunId: () => `run-${++n}` });
  return { hub, facts, mem, runtime };
}

/** Finish every running hub run, read them, repeat until nothing runs. */
async function drain(t: ReturnType<typeof setup>, rounds = 10) {
  for (let i = 0; i < rounds && t.hub.running().length; i++) {
    for (const r of t.hub.running()) t.hub.finish(r.id);
    await t.runtime.sync();
  }
}

function types(log: AGUIEvent[]) {
  return log.map((e) => e.type);
}

/** Hub run events only inside a run; every step closed before the run ends. */
function lifecycle(log: AGUIEvent[]) {
  let inRun = false;
  const steps = new Set<string>();
  for (const e of log) {
    expect(EventSchema.safeParse(e).success, e.type).toBe(true);
    if (e.type === EventType.RUN_STARTED) {
      expect(inRun).toBe(false);
      inRun = true;
    } else if (e.type === EventType.RUN_FINISHED || e.type === EventType.RUN_ERROR) {
      expect(inRun).toBe(true);
      expect([...steps]).toEqual([]);
      inRun = false;
    } else if (e.type === EventType.STEP_STARTED) steps.add(e.stepName);
    else if (e.type === EventType.STEP_FINISHED) expect(steps.delete(e.stepName)).toBe(true);
    else if (e.type !== EventType.STATE_DELTA && e.type !== EventType.STATE_SNAPSHOT) expect(inRun, `${e.type} outside a run`).toBe(true);
  }
}

describe("the Lead's plan", () => {
  it("plans the SOP's formats with their dependencies, and refuses a cycle", () => {
    const plan = planCampaign("integrated-campaign");
    expect(plan.map((t) => t.key)).toEqual(["brief", "brand-review", "compliance-review", "key-message", "copy", "design-brief-kv", "design-brief-social", "design-brief-storyboard", "visual-kv", "visual-social", "visual-storyboard", "compliance-final", "produce"]);
    expect(validatePlan(plan)).toBeNull();
    expect(validatePlan([{ key: "a", dependsOn: ["b"] }, { key: "b", dependsOn: ["a"] }])).toMatch(/cycle/);
    expect(validatePlan([{ key: "a", dependsOn: ["x"] }])).toMatch(/not planned/);
    const st = plan.map((t) => ({ ...t, status: t.key === "brief" ? "done" : "pending" }));
    expect(readyTasks(st).map((t) => t.key)).toEqual(["brand-review", "compliance-review"]);
    expect([...downstream(plan, ["copy"])].sort()).toEqual(["compliance-final", "copy", "produce"]);
  });
});

describe("crew profiles", () => {
  it("makes six hub profiles that run on the hub, each under its ceiling", () => {
    expect(crew.map((m) => m.handle)).toEqual(["lumen-lead", "lumen-brand-guardian", "lumen-compliance", "lumen-copywriter", "lumen-visual", "lumen-producer"]);
    for (const m of crew) {
      expect(m.permissions.credential).toEqual({ mode: "allowlist", allow: [] });
      expect(m.permissions.worker).toEqual({ mode: "allowlist", allow: [] });
      expect(m.permissions.tool.mode).toBe("allowlist");
    }
    const preset = CrewPresetSchema.parse({ models: ["m-1"], roles: { visual: { tools: ["read"] } }, brands: { lumen: { roles: { lead: { name: "Chief" } } } } });
    const custom = crewOf({ slug: "lumen", name: "Lumen" }, preset);
    expect(custom[0]!.name).toBe("Chief");
    expect(custom[4]!.permissions.tool.allow).toEqual(["read"]);
    expect(custom[4]!.permissions.model).toEqual({ mode: "allowlist", allow: ["m-1"] });
  });

  it("creates the missing ones and patches the changed ones with if_version", async () => {
    const calls: { method: string; path: string; body?: unknown }[] = [];
    const hub = async (path: string, init: RequestInit) => {
      const method = init.method ?? "GET";
      calls.push({ method, path, body: init.body ? JSON.parse(String(init.body)) : undefined });
      if (method !== "GET") return Response.json({}, { status: method === "POST" ? 201 : 200 });
      const handle = path.split("/").at(-1)!;
      if (handle === "lumen-lead") return Response.json({ error: "no" }, { status: 404 });
      const m = crew.find((c) => c.handle === handle)!;
      const same = { handle, name: m.name, description: m.description, instructions: m.instructions, runs_on: "hub", permissions: m.permissions, version: 3 };
      return Response.json(handle === "lumen-visual" ? { ...same, runs_on: "worker" } : same);
    };
    const out = await syncCrew(hub, "lumen-studio", crew);
    expect(out.map((o) => o.action)).toEqual(["created", "unchanged", "unchanged", "unchanged", "updated", "unchanged"]);
    expect(calls.find((c) => c.method === "POST")).toMatchObject({ path: "/v1/projects/lumen-studio/agents", body: { handle: "lumen-lead", runs_on: "hub" } });
    expect(calls.find((c) => c.method === "PATCH")).toMatchObject({ path: "/v1/projects/lumen-studio/agents/lumen-visual", body: { runs_on: "hub", if_version: 3 } });
    expect(profilePatch({ handle: "x", name: crew[0]!.name, description: crew[0]!.description, instructions: crew[0]!.instructions, runs_on: "hub", permissions: crew[0]!.permissions, version: 1 }, crew[0]!)).toBeNull();
  });

  it("keeps the credential allowlist the hub holds, unless the caller sets it (the Routing table's Apply)", async () => {
    const m = crew[1]!;
    const leased = { mode: "allowlist", allow: ["acct-openai"] };
    const onHub = { handle: m.handle, name: m.name, description: m.description, instructions: m.instructions, runs_on: "hub", permissions: { ...m.permissions, credential: leased }, version: 7 };
    // crew:sync and the Sync crew button build the crew with the axis closed: the hub's allowlist stays.
    expect(m.permissions.credential).toEqual({ mode: "allowlist", allow: [] });
    expect(profilePatch(onHub, m)).toBeNull();
    const wider = { ...m, permissions: { ...m.permissions, tool: { mode: "allowlist" as const, allow: ["read", "write"] } } };
    expect(profilePatch(onHub, wider)).toEqual({ permissions: { ...wider.permissions, credential: leased } });
    // Apply derives the accounts from the routed models and writes them, closing what no model needs any more.
    expect(profilePatch(onHub, m, { credential: "set" })).toEqual({ permissions: m.permissions });

    const patches: unknown[] = [];
    const hub = async (path: string, init: RequestInit) => {
      if ((init.method ?? "GET") === "GET") return Response.json(onHub);
      patches.push(JSON.parse(String(init.body)));
      return Response.json({});
    };
    expect((await syncCrew(hub, "lumen-studio", [m])).map((o) => o.action)).toEqual(["unchanged"]);
    expect((await syncCrew(hub, "lumen-studio", [m], { credential: "set" })).map((o) => o.action)).toEqual(["updated"]);
    expect(patches).toEqual([{ permissions: m.permissions, if_version: 7 }]);
  });
});

describe("the crew runtime", () => {
  let t: ReturnType<typeof setup>;
  beforeEach(() => {
    t = setup();
  });

  it("starts with the Lead's plan and dispatches the brief first, through DLP, under the Lead's profile", async () => {
    await t.runtime.start();
    expect(types(t.mem.log).slice(0, 5)).toEqual([EventType.RUN_STARTED, EventType.TOOL_CALL_START, EventType.TOOL_CALL_ARGS, EventType.TOOL_CALL_END, EventType.TOOL_CALL_RESULT]);
    expect(t.hub.dispatchedTasks()).toEqual(["brief"]);
    const inspect = t.hub.calls.findIndex((c) => c.path.endsWith("/dlp/inspect"));
    const post = t.hub.calls.findIndex((c) => c.path.endsWith("/task-runs"));
    expect(inspect).toBeGreaterThanOrEqual(0);
    expect(inspect).toBeLessThan(post);
    const sent = t.hub.calls[post]!.body as { task: string; profile: string; title: string };
    expect(sent.profile).toBe("lumen-lead");
    // What leaves is the text the DLP policy cleared, never the campaign's title.
    expect(sent.task).toContain("[card]");
    expect(sent.task).not.toContain("4111");
    expect(sent.title).not.toContain("Spring");
    const tools = t.mem.log.filter((e) => e.type === EventType.TOOL_CALL_START).map((e) => (e as { toolCallName: string }).toolCallName);
    expect(tools).toEqual(["plan_tasks", "brain_check", "dlp_inspect"]);
    expect(t.mem.state().crew.status).toBe("running");
    expect(t.mem.state().tasks.brief!.status).toBe("running");
    await expect(t.runtime.start()).rejects.toThrow(/already running/);
  });

  it("runs independent tasks in parallel and inspects every prompt", async () => {
    await t.runtime.start();
    t.hub.finish(1);
    t.hub.maxInFlight = 0;
    await t.runtime.sync();
    expect(t.hub.dispatchedTasks()).toEqual(["brief", "brand-review", "compliance-review"]);
    expect(t.hub.maxInFlight).toBe(2);
    await drain(t);
    const posts = t.hub.calls.filter((c) => c.path.endsWith("/task-runs")).length;
    const inspections = t.hub.calls.filter((c) => c.path.endsWith("/dlp/inspect")).length;
    expect(posts).toBe(planCampaign("key-visual").length);
    expect(inspections).toBe(posts);
    // The later prompts carry what the tasks before them made.
    const copy = t.hub.calls.find((c) => c.path.endsWith("/task-runs") && (c.body as { input: { task: string } }).input.task === "copy")!;
    expect((copy.body as { task: string }).task).toContain("output of run 2");
  });

  it("ends with the seven approval gates and an approval interrupt; a redo sends the work back, an approval ends it", async () => {
    await t.runtime.start();
    await drain(t);
    const s = t.mem.state();
    expect(s.crew.status).toBe("waiting");
    expect(s.interrupts).toHaveLength(1);
    expect(s.interrupts[0]).toMatchObject({ reason: "approval", responseSchema: { required: ["approved"] } });
    const gates = t.mem.log.filter((e) => e.type === EventType.TOOL_CALL_START && e.toolCallName === "approval_gate");
    expect(gates).toHaveLength(7);
    const finished = t.mem.log.at(-1)!;
    expect(finished).toMatchObject({ type: EventType.RUN_FINISHED, outcome: { type: "interrupt", interrupts: [{ reason: "approval" }] } });

    await expect(t.runtime.start()).rejects.toThrow(/answer every pending interrupt/);
    const id = s.interrupts[0]!.id;
    const before = t.hub.dispatchedTasks().length;
    await t.runtime.start({ resume: [{ interruptId: id, status: "resolved", payload: { approved: false, redo: ["copy"] } }] });
    expect(t.hub.dispatchedTasks().slice(before)).toEqual(["copy"]);
    expect(t.mem.state().tasks.produce!.status).toBe("pending");
    await drain(t);
    expect(t.hub.dispatchedTasks().slice(before)).toEqual(["copy", "compliance-final", "produce"]);
    const again = t.mem.state().interrupts[0]!.id;
    await t.runtime.start({ resume: [{ interruptId: again, status: "resolved", payload: { approved: true, note: "ship it" } }] });
    expect(t.mem.state().crew.status).toBe("done");
    expect(t.mem.log.at(-1)).toMatchObject({ type: EventType.RUN_FINISHED, outcome: { type: "success" }, result: { approved: true, note: "ship it" } });
    lifecycle(t.mem.log);
  });

  it("hands a sign-off's request for changes, its note and its open pins, to the agents redoing the work", async () => {
    await t.runtime.start();
    await drain(t);
    const s = t.mem.state();
    const tasks = s.order.map((k) => s.tasks[k]!).map((x) => ({ key: x.key, format: x.format ?? null }));
    const answer = redoAnswer(tasks, { level: "Legal", by: "Lan", note: "Add the rate's source.", pins: [{ format: "kv", version: 2, body: "The logo is too small" }] });
    expect(answer.redo).toEqual(["visual-kv"]);
    const before = t.hub.dispatchedTasks().length;
    await t.runtime.start({ resume: [{ interruptId: s.interrupts[0]!.id, status: "resolved", payload: answer }] });
    const role = s.tasks["visual-kv"]!.role;
    expect(t.mem.state().notes).toContainEqual(expect.objectContaining({ to: role, from: "review", text: answer.note }));
    expect(t.hub.dispatchedTasks().slice(before)).toEqual(["visual-kv"]);
    const sent = t.hub.calls.filter((c) => c.path.endsWith("/task-runs")).at(-1)!.body as { task: string };
    expect(sent.task).toContain("Add the rate's source.");
    expect(sent.task).toContain("- kv v2: The logo is too small");
  });

  it("holds production under the 28/35 angle gate until the angle is rescored", async () => {
    t = setup({ angle: 20 });
    await t.runtime.start();
    await drain(t);
    const s = t.mem.state();
    expect(s.crew.status).toBe("waiting");
    // The key message is the first task of the Translate step: it is the one held, and the work after it waits behind it.
    expect(s.tasks["key-message"]!.status).toBe("blocked");
    expect(s.tasks["key-message"]!.blocked).toMatchObject({ reason: "angle_gate" });
    expect(s.tasks.copy!.status).toBe("pending");
    expect(s.gates.angle).toEqual({ total: 20, passed: false });
    expect(t.hub.dispatchedTasks()).toEqual(["brief", "brand-review", "compliance-review"]);
    const gate = t.mem.log.find((e) => e.type === EventType.TOOL_CALL_START && e.toolCallName === "angle_gate");
    expect(gate).toBeDefined();
    expect(s.interrupts).toEqual([expect.objectContaining({ reason: "angle_gate", message: expect.stringContaining("20/35") })]);

    t.facts.angle = 30;
    await t.runtime.start({ resume: [{ interruptId: s.interrupts[0]!.id, status: "resolved" }] });
    expect(t.hub.dispatchedTasks().slice(3).sort()).toEqual(["key-message"]);
    lifecycle(t.mem.log);
  });

  it("never dispatches a prompt the DLP policy blocks, and waits for a person", async () => {
    t = setup({ brief: "BLOCK-ME" });
    await t.runtime.start();
    expect(t.hub.dispatchedTasks()).toEqual([]);
    const s = t.mem.state();
    expect(s.tasks.brief).toMatchObject({ status: "blocked", blocked: { reason: "dlp_block", message: "card x1" } });
    expect(s.interrupts[0]).toMatchObject({ reason: "dlp_block" });
    expect(t.mem.log.at(-1)).toMatchObject({ type: EventType.RUN_FINISHED, outcome: { type: "interrupt" } });
    // Cancelling the interrupt stops the crew.
    await t.runtime.start({ resume: [{ interruptId: s.interrupts[0]!.id, status: "cancelled" }] });
    expect(t.mem.state().crew.status).toBe("stopped");
    lifecycle(t.mem.log);
  });

  it("stops the whole crew, cancelling its hub runs, and resumes the stopped tasks", async () => {
    await t.runtime.start();
    t.hub.finish(1);
    await t.runtime.sync();
    expect(t.hub.running().map((r) => r.id)).toEqual([2, 3]);
    const out = await t.runtime.stop();
    expect(out).toEqual({ status: "stopped", cancelled: [2, 3] });
    expect(t.hub.calls.filter((c) => c.path.endsWith("/cancel")).map((c) => c.path)).toEqual(["/v1/projects/lumen-studio/runs/2/cancel", "/v1/projects/lumen-studio/runs/3/cancel"]);
    expect(t.mem.log.filter((e) => e.type === EventType.SUBAGENT_ERROR).map((e) => (e as { code?: string }).code)).toEqual(["cancelled", "cancelled"]);
    expect(t.mem.log.at(-1)).toMatchObject({ type: EventType.RUN_FINISHED, outcome: { type: "cancelled" } });
    expect(t.mem.state().tasks["brand-review"]!.status).toBe("stopped");
    // The cancelled runs' late events add nothing to the thread; only their trace reaches their agents' state.
    const n = t.mem.log.length;
    await t.runtime.sync();
    expect(types(t.mem.log.slice(n)).every((x) => x === EventType.STATE_DELTA)).toBe(true);
    expect(t.mem.state().agents.brand_guardian!.traced).toEqual([2]);

    const { status } = await t.runtime.resume();
    expect(status).toBe("running");
    expect(t.hub.dispatchedTasks()).toEqual(["brief", "brand-review", "compliance-review", "brand-review", "compliance-review"]);
    expect(t.mem.state().tasks.brief!.status).toBe("done");
    await drain(t);
    expect(t.mem.state().crew.status).toBe("waiting");
    lifecycle(t.mem.log);
  });

  it("fails the run with RUN_ERROR when a task fails, and stops the rest", async () => {
    await t.runtime.start();
    t.hub.finish(1);
    await t.runtime.sync();
    t.hub.finish(2, "", "failed");
    await t.runtime.sync();
    expect(t.mem.state().crew.status).toBe("failed");
    expect(t.mem.log.find((e) => e.type === EventType.RUN_ERROR)).toMatchObject({ code: "task_failed", message: expect.stringContaining("brand-review") });
    expect(t.hub.calls.filter((c) => c.path.endsWith("/cancel")).map((c) => c.path)).toEqual(["/v1/projects/lumen-studio/runs/3/cancel"]);
    await t.runtime.resume();
    expect(t.hub.dispatchedTasks().slice(3)).toEqual(["brand-review", "compliance-review"]);
    lifecycle(t.mem.log);
  });

  it("counts each agent's cost and time from the hub's runs", async () => {
    await t.runtime.start();
    await drain(t);
    const s = t.mem.state();
    expect(s.agents.lead).toMatchObject({ runs: [1], costUsd: 0.25, durationMs: 90_000, inputTokens: 1000, outputTokens: 200 });
    // The visual agent ran two tasks per format of the SOP: its design brief, then the visual.
    expect(s.agents.visual).toMatchObject({ costUsd: 1, durationMs: 360_000 });
    expect(s.agents.visual!.runs).toHaveLength(4);
    expect(s.tasks.brief).toMatchObject({ costUsd: 0.25, durationMs: 90_000, output: "output of run 1", brain: { passed: true } });
    expect(spentOf({ usage: { total_cost_usd: 0.1 }, leased_at: "2026-11-20T10:00:00Z", finished_at: "2026-11-20T10:00:10Z" }, freshTranslator())).toEqual({ costUsd: 0.1, known: true, durationMs: 10_000, tokens: null });
    // The hub's ledger wins over what the worker reported with the end; nothing reported is not a known 0.
    expect(spentOf({ spend: { cost_usd: 0.3 }, usage: { total_cost_usd: 0.9 } }, freshTranslator())).toMatchObject({ costUsd: 0.3, known: true });
    expect(spentOf({ spend: null, usage: null }, freshTranslator())).toMatchObject({ costUsd: 0, known: false });
  });

  it("ends a run in the thread only once its last page of events is read", async () => {
    await t.runtime.start();
    t.hub.pageSize = 1;
    const run = t.hub.runs.get(1)!;
    for (let i = 0; i < 25; i++) run.events.push({ seq: run.events.length + 1, at: "2026-11-20T10:00:30Z", kind: "agent_message_chunk", body: { content: { type: "text", text: `part ${i} ` } } });
    t.hub.finish(1, "the end");
    const finished = () => t.mem.log.filter((e) => e.type === EventType.SUBAGENT_FINISHED && e.subagentRunId === "hub-run-1");
    await t.runtime.sync(); // 20 pages of one event: the run is done, its events are not all read
    expect(finished()).toHaveLength(0);
    expect(t.mem.state().tasks.brief!.status).toBe("running");
    await t.runtime.sync();
    expect(finished()).toHaveLength(1);
    const text = t.mem.log.filter((e) => e.type === EventType.TEXT_MESSAGE_CONTENT && e.subagentRunId === "hub-run-1");
    expect(text.map((e) => (e as { delta: string }).delta).join("")).toBe(Array.from({ length: 25 }, (_, i) => `part ${i} `).join("") + "the end");
  });

  it("translates the hub runs' events into the thread, each event once", async () => {
    await t.runtime.start();
    t.hub.finish(1, "the working brief");
    await t.runtime.sync();
    await t.runtime.sync();
    const text = t.mem.log.filter((e) => e.type === EventType.TEXT_MESSAGE_CONTENT && e.subagentRunId === "hub-run-1");
    expect(text.map((e) => (e as { delta: string }).delta)).toEqual(["the working brief"]);
    expect(t.mem.log.filter((e) => e.type === EventType.SUBAGENT_STARTED && e.subagentRunId === "hub-run-1")).toHaveLength(1);
    expect(t.mem.log.filter((e) => e.type === EventType.SUBAGENT_FINISHED && e.subagentRunId === "hub-run-1")).toHaveLength(1);
  });
});

describe("the crew's cost cap, messages and trace", () => {
  it("stops the crew when what it spent reaches the campaign's cap, and a resume does not reset it", async () => {
    const t = setup({ capUsd: 0.6 });
    await t.runtime.start();
    expect(t.mem.state().crew).toMatchObject({ capUsd: 0.6, spentUsd: 0, costKnown: false });
    t.hub.finish(1);
    await t.runtime.sync();
    t.hub.finish(2);
    t.hub.finish(3);
    await t.runtime.sync();
    // Three runs of 0.25 USD each: the third crosses the cap.
    expect(t.mem.state().crew).toMatchObject({ status: "stopped", stopReason: "cost_cap", spentUsd: 0.75 });
    expect(t.mem.log.find((e) => e.type === EventType.RUN_ERROR)).toMatchObject({ code: "cost_cap", message: expect.stringContaining("0.60 USD") });
    expect(t.hub.dispatchedTasks()).toEqual(["brief", "brand-review", "compliance-review"]);
    await expect(t.runtime.resume()).rejects.toMatchObject({ status: 409 });
    expect(t.mem.state().crew).toMatchObject({ status: "stopped", spentUsd: 0.75, stopReason: "cost_cap" });
    expect(t.hub.dispatchedTasks()).toHaveLength(3);
    expect(crewSummary(t.mem.state())).toMatchObject({ action: null, costKnown: true });
    lifecycle(t.mem.log);
  });

  it("carries what the crew spent across a stop and a resume", async () => {
    const t = setup({ capUsd: 2 });
    await t.runtime.start();
    t.hub.finish(1);
    await t.runtime.sync();
    await t.runtime.stop();
    expect(t.mem.state().crew.spentUsd).toBe(0.25);
    await t.runtime.resume();
    expect(t.mem.state().crew).toMatchObject({ status: "running", spentUsd: 0.25, stopReason: null });
  });

  it("counts a running run's spend from the hub's ledger against the cap and cancels what runs once it is reached", async () => {
    const t = setup({ capUsd: 0.5 });
    await t.runtime.start();
    const run = t.hub.runs.get(1)!;
    // A Claude Code usage report as the worker sends it (evo_agents/worker/runtimes/common.py::usage_update), and the
    // hub's ledger of the run (its own share of the session).
    run.events.push({
      seq: run.events.length + 1,
      at: "2026-11-20T10:00:10Z",
      kind: "usage_update",
      body: { usage: { input_tokens: 900, output_tokens: 120 }, cost: { amount: 0.9, currency: "USD" }, numTurns: 1, durationMs: 9000, session_id: "s-1" },
    });
    run.spendUsd = 0.7;
    await t.runtime.sync();
    expect(t.mem.state().crew).toMatchObject({ status: "stopped", stopReason: "cost_cap", spentUsd: 0.7, costKnown: true });
    expect(t.mem.state().agents.lead).toMatchObject({ costUsd: 0.7 });
    expect(t.hub.calls.filter((c) => c.path.endsWith("/cancel")).map((c) => c.path)).toEqual(["/v1/projects/lumen-studio/runs/1/cancel"]);
    // The cancelled run's final spend and trace are read on the next sync.
    run.spendUsd = 0.72;
    await t.runtime.sync();
    expect(t.mem.state().crew.spentUsd).toBe(0.72);
    expect(t.mem.state().agents.lead).toMatchObject({ costUsd: 0.72, traced: [1] });
    lifecycle(t.mem.log);
  });

  it("follows a run the hub retried without carrying the lost run's spend over", async () => {
    const t = setup({ capUsd: 2 });
    await t.runtime.start();
    t.hub.runs.get(1)!.spendUsd = 0.3;
    await t.runtime.sync();
    expect(t.mem.state().crew.spentUsd).toBe(0.3);
    const next = t.hub.retry(1);
    await t.runtime.sync();
    expect(t.mem.state().tasks.brief).toMatchObject({ status: "running", hubRunId: next.id, costUsd: 0.3 });
    expect(t.mem.state().crew.spentUsd).toBe(0.3);
    t.hub.finish(next.id);
    await t.runtime.sync();
    // The lost run's 0.30 USD and the next attempt's 0.25 USD, each counted once.
    expect(t.mem.state().crew.spentUsd).toBe(0.55);
    expect(t.mem.state().tasks.brief).toMatchObject({ status: "done", costUsd: 0.55 });
    expect(t.mem.state().agents.lead).toMatchObject({ costUsd: 0.55 });
  });

  it("counts the cost the usage events report when the hub's run gives no spend", async () => {
    const t = setup({ capUsd: 0.5 });
    await t.runtime.start();
    const run = t.hub.runs.get(1)!;
    // opencode reports each step's own cost.
    for (const amount of [0.2, 0.35]) {
      run.events.push({ seq: run.events.length + 1, at: "2026-11-20T10:00:10Z", kind: "usage_update", body: { usage: { input: 10, output: 5 }, cost: { amount, currency: "USD" }, reason: "stop" } });
    }
    await t.runtime.sync();
    expect(t.mem.state().crew).toMatchObject({ status: "stopped", stopReason: "cost_cap", spentUsd: 0.55, costKnown: true });
  });

  it("puts a person's message in the thread and in the agent's next prompt, through DLP", async () => {
    const t = setup();
    await t.runtime.start();
    const out = await t.runtime.message({ to: "copywriter", from: "linh", text: "Keep it short. Card 4111 1111 1111 1111." });
    expect(out.delivered).toBeNull();
    const start = t.mem.log.find((e) => e.type === EventType.TEXT_MESSAGE_START && e.role === "user")!;
    expect(start).toMatchObject({ name: "linh", metadata: { evo: { to: "lumen-copywriter", role: "copywriter" } } });
    expect(t.mem.state().notes).toMatchObject([{ to: "copywriter", from: "linh", delivered: null }]);
    await drain(t);
    // The copywriter's first task is the key message: the message reaches its next prompt there.
    const copy = t.hub.calls.find((c) => c.path.endsWith("/task-runs") && (c.body as { input: { task: string } }).input.task === "key-message")!;
    const prompt = (copy.body as { task: string }).task;
    expect(prompt).toContain("## Messages from the team");
    expect(prompt).toContain("linh: Keep it short.");
    // The prompt leaves as DLP cleared it.
    expect(prompt).not.toContain("4111");
    expect(t.mem.state().notes![0]!.delivered).toBe("prompt");
    // Delivered once: the next prompt of the same agent does not carry it again.
    const other = t.hub.calls.filter((c) => c.path.endsWith("/task-runs") && (c.body as { input: { role: string } }).input.role === "brand_guardian");
    expect(other.every((c) => !(c.body as { task: string }).task.includes("Keep it short"))).toBe(true);
    lifecycle(t.mem.log);
  });

  it("hands a message to the agent's hub run when the hub takes one, and refuses what DLP blocks", async () => {
    const t = setup();
    await t.runtime.start();
    t.hub.takesMessages = true;
    const out = await t.runtime.message({ to: "lead", from: "linh", text: "Card 4111 1111 1111 1111 is the test card." });
    expect(out.delivered).toBe("live");
    const sent = t.hub.calls.find((c) => c.path === "/v1/projects/lumen-studio/runs/1/messages")!;
    expect(sent.body).toEqual({ text: "Card [card] is the test card." });
    expect(t.mem.state().notes![0]!.delivered).toBe("live");
    t.hub.takesMessages = false;
    expect((await t.runtime.message({ to: "lead", from: "linh", text: "and one more" })).delivered).toBeNull();
    const n = t.mem.log.length;
    await expect(t.runtime.message({ to: "lead", from: "linh", text: "BLOCK-ME" })).rejects.toMatchObject({ status: 422 });
    expect(t.mem.log.length).toBe(n);
  });

  it("adds the hub's trace of each ended run to its agent once", async () => {
    const t = setup();
    await t.runtime.start();
    await drain(t);
    await t.runtime.sync();
    const lead = t.mem.state().agents.lead!;
    expect(lead.tools).toEqual({ Read: { calls: 3, errors: 1 } });
    expect(lead.traced).toEqual([1]);
    expect(t.mem.state().agents.visual!.tools).toEqual({ Read: { calls: 12, errors: 4 } });
  });

  it("reads a trace that failed again on the next syncs, and marks the counts partial until it is in", async () => {
    const t = setup();
    await t.runtime.start();
    t.hub.traceFailures = 1;
    t.hub.finish(1);
    await t.runtime.sync();
    const initial = initialCrewState({ id: "c-1", title: "Spring", sop: "key-visual" }, crew);
    const fold = () => foldCrewEvents([{ type: EventType.STATE_SNAPSHOT, snapshot: initial }, ...t.mem.log]);
    expect(t.mem.state().agents.lead!.traced).toBeUndefined();
    expect(agentDetail(fold(), "lead", Date.now())!.toolsPartial).toBe(true);
    await t.runtime.sync();
    expect(t.mem.state().agents.lead).toMatchObject({ tools: { Read: { calls: 3, errors: 1 } }, traced: [1] });
    expect(agentDetail(fold(), "lead", Date.now())!.toolsPartial).toBe(false);
  });

  it("gives up on a trace after a few failed tries, and the counts stay partial", async () => {
    const t = setup();
    await t.runtime.start();
    t.hub.traceFailures = TRACE_TRIES;
    t.hub.finish(1);
    for (let n = 0; n < TRACE_TRIES + 1; n++) await t.runtime.sync();
    const calls = t.hub.calls.filter((c) => c.path === "/v1/projects/lumen-studio/runs/1/tool-stats").length;
    expect(calls).toBe(TRACE_TRIES);
    expect(t.mem.state().agents.lead!.traced).toBeUndefined();
    const initial = initialCrewState({ id: "c-1", title: "Spring", sop: "key-visual" }, crew);
    expect(agentDetail(foldCrewEvents([{ type: EventType.STATE_SNAPSHOT, snapshot: initial }, ...t.mem.log]), "lead", Date.now())!.toolsPartial).toBe(true);
  });

  it("gives the crew screen its figures from the thread's log", async () => {
    const t = setup();
    const initial = initialCrewState({ id: "c-1", title: "Spring", sop: "key-visual" }, crew);
    await t.runtime.start();
    await drain(t);
    const f = foldCrewEvents([{ type: EventType.STATE_SNAPSHOT, snapshot: initial }, ...t.mem.log]);
    expect(f.state).toEqual(t.mem.state());
    const tl = crewTimeline(f, Date.parse("2026-11-20T12:00:00Z"));
    const bars = tl.lanes.flatMap((l) => l.bars);
    expect(bars.filter((b) => b.kind === "done").map((b) => b.task).sort()).toEqual(Object.keys(t.mem.state().tasks).sort());
    const lead = agentDetail(f, "lead", Date.now())!;
    expect(lead).toMatchObject({ costUsd: 0.25, durationMs: 90_000, toolCalls: 3 });
  });
});

describe("fitPrompt", () => {
  it("shrinks a prompt of Vietnamese outputs under the hub's task size, and leaves a small one whole", async () => {
    const { fitPrompt, MAX_PROMPT_BYTES } = await import("@/lib/crew/runtime");
    const out = "Tuân thủ: cần đối chiếu thể lệ, điều kiện và hạn mức trước khi phát hành. ".repeat(400);
    const build = (scale: number) => [1, 2, 3, 4].map((i) => `## Bước ${i}\n${out.slice(0, Math.floor(4000 * scale))}`).join("\n\n");
    expect(Buffer.byteLength(build(1), "utf8")).toBeGreaterThan(16 * 1024);
    const fitted = fitPrompt(build);
    expect(Buffer.byteLength(fitted, "utf8")).toBeLessThanOrEqual(MAX_PROMPT_BYTES);
    expect(fitted).toContain("## Bước 4");
    expect(fitPrompt(() => "ngắn")).toBe("ngắn");
    expect(Buffer.byteLength(fitPrompt(() => "ư".repeat(20000)), "utf8")).toBeLessThanOrEqual(MAX_PROMPT_BYTES);
  });
});
