import { randomUUID } from "node:crypto";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { EventType, type AGUIEvent } from "@ag-ui/core";
import { and, eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import * as schema from "@/db/schema";
import { eventsOf, type ThreadRecord, type ThreadStore } from "@/lib/agui/store";
import {
  cleanThresholds,
  groupLedger,
  ledgerCsv,
  percentOf,
  periodEnd,
  periodStart,
  reached,
  refusalOf,
  subjectAt,
  totalsCsv,
  verdict,
  type Budget,
  type BudgetState,
  type LedgerRow,
  type SpendScope,
} from "@/lib/budgets/model";
import type { BudgetGate, GateAnswer } from "@/lib/budgets/store";
import type { Adapter, Step } from "@/lib/connectors/adapters";
import { blankGovernance, type Governance } from "@/lib/connectors/governance";
import { connectorById } from "@/lib/connectors/registry";
import { governedCall, type CallInput, type CallRecord, type ConnectorStore, type ServiceDeps } from "@/lib/connectors/service";
import { crewOf } from "@/lib/crew/profiles";
import { CrewRuntime, initialCrewInternal, initialCrewState, type CampaignFacts, type CrewBudget, type CrewInternal, type CrewState } from "@/lib/crew/runtime";
import { GATES, type GateResult } from "@/lib/review/gates";
import { fixtureRoute } from "./route-fixtures";

// Budgets (step 10): the levels and periods, the verdict at the limit, the alerts' thresholds, the ledger and its CSV;
// the gate every governed call and every crew run asks; the store on a real PostgreSQL when TEST_DATABASE_URL names a
// server this test may create a scratch database on; and the routes' permission check. The hub and the providers are
// fakes; every key is an obviously fake string.

const h = vi.hoisted(() => ({
  pool: null as unknown as import("pg").Pool | null,
  session: null as null | { token: string; login: string; admin: boolean; expiresAt: string },
}));
vi.mock("@/lib/session", () => ({ currentSession: async () => h.session }));
vi.mock("@/db/client", async () => {
  const { drizzle: d } = await import("drizzle-orm/node-postgres");
  const s = await import("@/db/schema");
  return { db: () => (h.pool ? d(h.pool, { schema: s }) : ({} as never)) };
});

const budget = (extra: Partial<Budget> = {}): Budget => ({
  level: "campaign",
  subject: "c-1",
  period: "month",
  limitUsd: 100,
  thresholds: [50, 80, 100],
  atLimit: "block",
  source: "budget",
  ...extra,
});
const state = (b: Partial<Budget>, spentUsd: number, grantedUsd = 0): BudgetState => ({ budget: budget(b), spentUsd, grantedUsd });
const scope: SpendScope = { spaceId: "s-1", campaignId: "c-1", login: "linh.tran", connector: "firefly", agent: "visual.key_visual" };

describe("the budget model", () => {
  it("names the subject a spend has at each level", () => {
    expect(subjectAt("workspace", scope)).toBe("");
    expect(subjectAt("space", scope)).toBe("s-1");
    expect(subjectAt("person", scope)).toBe("linh.tran");
    expect(subjectAt("agent", scope)).toBe("visual.key_visual");
    expect(subjectAt("campaign", { ...scope, campaignId: null })).toBeNull();
  });

  it("starts a month on its first day and a quarter on its first month, in UTC", () => {
    const at = new Date("2026-11-27T23:30:00Z");
    expect(periodStart("month", at).toISOString()).toBe("2026-11-01T00:00:00.000Z");
    expect(periodEnd("month", at).toISOString()).toBe("2026-12-01T00:00:00.000Z");
    expect(periodStart("quarter", at).toISOString()).toBe("2026-10-01T00:00:00.000Z");
    expect(periodEnd("quarter", at).toISOString()).toBe("2027-01-01T00:00:00.000Z");
  });

  it("keeps whole thresholds from 1 to 100, always with 100", () => {
    expect(cleanThresholds([80, 50, 50])).toEqual([50, 80, 100]);
    expect(cleanThresholds([])).toEqual([100]);
    expect(cleanThresholds([0])).toBeNull();
    expect(cleanThresholds([50.5])).toBeNull();
    expect(cleanThresholds("50")).toBeNull();
  });

  it("counts the approved overruns into the limit, and alerts at each threshold reached", () => {
    expect(percentOf(state({}, 84))).toBe(84);
    expect(percentOf(state({}, 84, 20))).toBe(70);
    expect(percentOf(state({ limitUsd: 0 }, 0.01))).toBe(100);
    expect(reached(state({}, 84))).toEqual([50, 80]);
    expect(reached(state({}, 100))).toEqual([50, 80, 100]);
  });

  it("lets a spend under every limit go", () => {
    expect(verdict([state({}, 50), state({ level: "workspace", subject: "" }, 10)], 5)).toEqual({ ok: true });
  });

  it("blocks before it asks, and asks the broadest budget for what passes its limit", () => {
    const ask = state({ level: "campaign", atLimit: "ask" }, 99.5);
    const block = state({ level: "agent", subject: "visual.key_visual", atLimit: "block", limitUsd: 10 }, 10);
    expect(verdict([ask, block], 1)).toMatchObject({ ok: false, action: "block", budget: { level: "agent" } });
    const wide = state({ level: "space", subject: "s-1", atLimit: "ask", limitUsd: 1000 }, 1000);
    expect(verdict([ask, wide], 1)).toMatchObject({ ok: false, action: "ask", budget: { level: "space" }, shortUsd: 1 });
    expect(verdict([ask], 3)).toMatchObject({ ok: false, action: "ask", shortUsd: 3 });
  });

  it("keeps the reasons of the caps it took over", () => {
    expect(refusalOf("connector")).toBe("connector_cap");
    expect(refusalOf("agent")).toBe("agent_cap");
    expect(refusalOf("person")).toBe("budget");
  });
});

const row = (extra: Partial<LedgerRow>): LedgerRow => ({
  id: randomUUID(),
  at: "2026-11-20T10:00:00.000Z",
  kind: "call",
  connector: "firefly",
  agent: "visual.key_visual",
  what: "Adobe Firefly, image4_standard",
  detail: "",
  campaignId: "c-1",
  campaign: "Spring card launch",
  login: "linh.tran",
  person: "Linh Tran",
  costUsd: 0.04,
  ...extra,
});

describe("the ledger", () => {
  const rows = [
    row({}),
    row({ costUsd: 0.07, connector: "gptimage" }),
    row({ kind: "run", connector: "hub", agent: "lumen-lead", what: "brief", costUsd: 0.25, login: "mai.hoang", person: "Mai Hoang" }),
    row({ kind: "run", connector: "hub", agent: "lumen-copywriter", what: "copy", costUsd: 0.5, campaignId: null, campaign: null, login: null, person: null }),
  ];

  it("sums connector calls and hub runs by connector, agent, campaign and person, the most spent first", () => {
    expect(groupLedger(rows, "connector")).toEqual([
      { key: "hub", label: "hub", calls: 0, runs: 2, costUsd: 0.75 },
      { key: "gptimage", label: "gptimage", calls: 1, runs: 0, costUsd: 0.07 },
      { key: "firefly", label: "firefly", calls: 1, runs: 0, costUsd: 0.04 },
    ]);
    expect(groupLedger(rows, "campaign").map((t) => [t.label, t.calls, t.runs, t.costUsd])).toEqual([
      ["-", 0, 1, 0.5],
      ["Spring card launch", 2, 1, 0.36],
    ]);
    expect(groupLedger(rows, "person").map((t) => t.label)).toEqual(["-", "Mai Hoang", "Linh Tran"]);
    expect(groupLedger(rows, "agent")).toHaveLength(3);
  });

  it("exports exactly the rows given as CSV, and quotes what a spreadsheet would run", () => {
    const csv = ledgerCsv([row({ what: "=HYPERLINK(\"x\")", detail: "a, b" })]);
    const [head, line, end] = csv.split("\r\n");
    expect(head).toBe("time,kind,connector,agent,what,detail,campaign,person,cost_usd");
    expect(line).toBe('2026-11-20T10:00:00.000Z,call,firefly,visual.key_visual,"\'=HYPERLINK(""x"")","a, b",Spring card launch,Linh Tran,0.040000');
    expect(end).toBe("");
    expect(totalsCsv(groupLedger(rows, "connector"), "connector").split("\r\n")[1]).toBe("hub,0,2,0.750000");
  });
});

// The governed call with a gate that answers from a script.

const approval = { by: "reviewer", at: "2026-10-01T00:00:00Z" };
const approved = (id: string, extra: Partial<Governance> = {}): Governance => ({
  ...blankGovernance(id),
  itApproval: approval,
  legalApproval: approval,
  regionApproval: connectorById(id)?.regionGate ? approval : null,
  ...extra,
});

function memoryStore(opts: { governance?: Record<string, Governance>; keys?: string[]; spent?: Record<string, number> } = {}) {
  const calls: CallRecord[] = [];
  const store: ConnectorStore = {
    governance: async (c) => opts.governance?.[c] ?? blankGovernance(c),
    hasKey: async (c) => (opts.keys ?? []).includes(c),
    credentials: async (c) => ((opts.keys ?? []).includes(c) ? { apiKey: `fake-key-${c}` } : null),
    spaceEnabled: async () => true,
    route: async (slot) => fixtureRoute(slot),
    connectorSpent: async (c) => opts.spent?.[c] ?? 0,
    slotSpent: async () => 0,
    record: async (call) => {
      calls.push(call);
      return `call-${calls.length}`;
    },
    enqueue: async () => ({ jobId: "job-1", webhookUrl: null }),
    started: async () => undefined,
    settle: async () => true,
  };
  return { store, calls };
}

const image = (): Step => ({ state: "done", outputs: [{ kind: "bytes", bytes: new Uint8Array([1]), contentType: "image/png" }], usage: { units: 1, costUsd: 0.04 } });

function scripted(id: string, ...steps: Step[]) {
  const seen: string[] = [];
  const adapter: Adapter = {
    id: id as Adapter["id"],
    async submit(req) {
      seen.push(req.model);
      const s = steps.shift();
      if (!s) throw new Error("no scripted step");
      return s;
    },
    webhook: () => null,
  };
  return { adapter, seen };
}

function fakeGate(answer: (s: SpendScope, est: number) => GateAnswer) {
  const checked: { scope: SpendScope; est: number }[] = [];
  const spent: SpendScope[] = [];
  const gate: BudgetGate = {
    check: async (s, est) => {
      checked.push({ scope: s, est });
      return answer(s, est);
    },
    spent: async (s) => {
      spent.push(s);
    },
  };
  return { gate, checked, spent };
}

const refusal = (b: Partial<Budget>, action: "block" | "ask", message: string): GateAnswer => ({
  ok: false,
  action,
  reason: refusalOf(b.level ?? "campaign"),
  message,
  requestId: action === "ask" ? "req-1" : null,
  budget: budget(b),
});

function depsOf(store: ConnectorStore, adapters: Record<string, Adapter>, budgets?: BudgetGate) {
  const events: { campaign: string; events: AGUIEvent[] }[] = [];
  const deps: ServiceDeps = {
    store,
    hub: async (path: string, init: RequestInit) => {
      if (!path.endsWith("/dlp/inspect")) throw new Error(`unexpected hub call ${path}`);
      return Response.json({ mode: "redact", blocked: false, text: (JSON.parse(String(init.body)) as { text: string }).text, findings: [] });
    },
    http: (async () => {
      throw new Error("no network in tests");
    }) as typeof fetch,
    adapters,
    ingest: async (outputs) => outputs.map((_, i) => `asset-${i + 1}`),
    emit: async (campaign, evs) => {
      events.push({ campaign, events: evs });
    },
    budgets,
    now: () => new Date("2026-11-15T10:00:00Z"),
  };
  return { deps, events };
}

const call = (extra: Partial<CallInput> = {}): CallInput => ({
  slot: "visual.key_visual",
  spaceId: "space-1",
  hubProject: "demo-project",
  campaignId: "campaign-1",
  prompt: "a lantern at dusk",
  level: "internal",
  login: "linh.tran",
  memberId: "member-1",
  ...extra,
});

describe("governedCall under the budgets", () => {
  const both = { keys: ["firefly", "gptimage"], governance: { firefly: approved("firefly"), gptimage: approved("gptimage") } };

  it("asks the gate with the call's scope and estimate, and counts the spend after", async () => {
    const { store } = memoryStore(both);
    const fire = scripted("firefly", image());
    const g = fakeGate(() => ({ ok: true }));
    const r = await governedCall(depsOf(store, { firefly: fire.adapter }, g.gate).deps, call());
    expect(r).toMatchObject({ status: "ok", target: { connector: "firefly" } });
    expect(g.checked).toEqual([{ scope: { spaceId: "space-1", campaignId: "campaign-1", login: "linh.tran", connector: "firefly", agent: "visual.key_visual" }, est: 0.04 }]);
    expect(g.spent).toEqual([g.checked[0]!.scope]);
  });

  it("falls back when the primary's connector budget blocks, with the cap's reason in the thread", async () => {
    const { store, calls } = memoryStore(both);
    const fire = scripted("firefly");
    const gpt = scripted("openai-image", image());
    const g = fakeGate((s) => (s.connector === "firefly" ? refusal({ level: "connector", subject: "firefly" }, "block", "connector budget Adobe Firefly blocked") : { ok: true }));
    const { deps, events } = depsOf(store, { firefly: fire.adapter, "openai-image": gpt.adapter }, g.gate);
    const r = await governedCall(deps, call());
    expect(r).toMatchObject({ status: "ok", target: { connector: "gptimage" }, fallbackFrom: { reason: "connector_cap" } });
    expect(fire.seen).toEqual([]);
    expect(calls).toMatchObject([{ status: "ok", connector: "gptimage", fallbackFrom: "firefly:image4_standard" }]);
    expect(events[0]!.events[0]).toMatchObject({ type: "CUSTOM", name: "evo.connector_fallback", value: { reason: "connector_cap" } });
  });

  it("refuses the call when a campaign budget blocks or holds it for an overrun approval", async () => {
    for (const action of ["block", "ask"] as const) {
      const { store } = memoryStore(both);
      const fire = scripted("firefly", image());
      const g = fakeGate(() => refusal({ level: "campaign", atLimit: action }, action, `the campaign budget Spring ${action}`));
      const r = await governedCall(depsOf(store, { firefly: fire.adapter }, g.gate).deps, call());
      expect(r.status).toBe("refused");
      expect(r.status === "refused" && r.skipped.map((s) => [s.reason, s.message])).toEqual([
        ["budget", `the campaign budget Spring ${action}`],
        ["budget", `the campaign budget Spring ${action}`],
      ]);
      expect(fire.seen).toEqual([]);
      expect(g.spent).toEqual([]);
    }
  });

  it("leaves the connector's cap to its budget level instead of counting it twice", async () => {
    const { store } = memoryStore({ ...both, governance: { ...both.governance, firefly: approved("firefly", { monthlyCapUsd: 100 }) }, spent: { firefly: 100 } });
    const fire = scripted("firefly", image());
    const g = fakeGate(() => ({ ok: true }));
    expect(await governedCall(depsOf(store, { firefly: fire.adapter }, g.gate).deps, call())).toMatchObject({ status: "ok", target: { connector: "firefly" } });
    // Without the budgets, the cap holds as before.
    const { store: old } = memoryStore({ ...both, governance: { ...both.governance, firefly: approved("firefly", { monthlyCapUsd: 100 }) }, spent: { firefly: 100 } });
    const gpt = scripted("openai-image", image());
    expect(await governedCall(depsOf(old, { "openai-image": gpt.adapter }).deps, call())).toMatchObject({ target: { connector: "gptimage" }, fallbackFrom: { reason: "connector_cap" } });
  });

  it("does not ask the gate for a sandbox call, which spends nothing", async () => {
    const { store } = memoryStore();
    const g = fakeGate(() => refusal({}, "block", "no"));
    expect(await governedCall(depsOf(store, {}, g.gate).deps, call())).toMatchObject({ status: "sandbox" });
    expect(g.checked).toEqual([]);
  });
});

// The crew under a budget, against a thread in memory and a hub in memory.

function memStore(s: CrewState, i: CrewInternal) {
  let rec: ThreadRecord<CrewState, CrewInternal> = { id: "thread-1", seq: 0, state: s, internal: i };
  const log: AGUIEvent[] = [];
  const store: ThreadStore<CrewState, CrewInternal> = {
    async read() {
      return structuredClone(rec);
    },
    async write(fn) {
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

/** The hub routes a crew run calls: runs start running and end when `finish` says so, each spending 0.25 USD. */
function crewHub() {
  const runs = new Map<number, { task: number; state: string; output: string | null; events: { seq: number; at: string; kind: string; body: object }[]; spend: number | null }>();
  let next = 1;
  const p = "/v1/projects/lumen-studio";
  const call = async (path: string, init: RequestInit): Promise<Response> => {
    const method = init.method ?? "GET";
    const body = typeof init.body === "string" && init.body ? JSON.parse(init.body) : undefined;
    if (method === "POST" && path === `${p}/dlp/inspect`) return Response.json({ mode: "redact", blocked: false, text: body.text, findings: [] });
    if (method === "POST" && path === `${p}/task-runs`) {
      const id = next++;
      runs.set(id, { task: 800 + id, state: "running", output: null, spend: null, events: [{ seq: 1, at: "2026-11-20T10:00:00Z", kind: "state", body: { from: "queued", to: "running" } }] });
      return Response.json({ task_id: 800 + id, run_id: id, attempt: 1, state: "queued", output: null });
    }
    let m = path.match(/\/task-runs\/(\d+)$/);
    if (m) {
      const [id, r] = [...runs.entries()].find(([, r]) => r.task === Number(m![1]))!;
      return Response.json({ task_id: r.task, run_id: id, attempt: 1, state: r.state, output: r.output });
    }
    m = path.match(/\/runs\/(\d+)\/events\?after=(\d+)$/);
    if (m) {
      const r = runs.get(Number(m[1]))!;
      return Response.json({ run_id: Number(m[1]), state: r.state, last_seq: r.events.length, events: r.events.filter((e) => e.seq > Number(m![2])), more: false });
    }
    m = path.match(/\/runs\/(\d+)\/tool-stats$/);
    if (m) return Response.json({ run_id: Number(m[1]), tools: [] });
    m = path.match(/\/runs\/(\d+)\/cancel$/);
    if (m) {
      runs.get(Number(m[1]))!.state = "cancelled";
      return Response.json({ ok: true });
    }
    m = path.match(/\/runs\/(\d+)$/);
    if (m) {
      const r = runs.get(Number(m[1]))!;
      const ended = r.state !== "running";
      return Response.json({
        id: Number(m[1]),
        state: r.state,
        usage: ended ? { input_tokens: 1000, output_tokens: 200 } : null,
        spend: r.spend === null ? null : { cost_usd: r.spend, reported_usd: r.spend, estimated_usd: null, models: [], sessions: 1 },
        started_at: "2026-11-20T10:00:00Z",
        finished_at: ended ? "2026-11-20T10:01:30Z" : null,
      });
    }
    return Response.json({ error: "no route" }, { status: 404 });
  };
  const finish = (id: number) => {
    const r = runs.get(id)!;
    const n = r.events.length;
    r.events.push(
      { seq: n + 1, at: "2026-11-20T10:01:00Z", kind: "agent_message_chunk", body: { content: { type: "text", text: `output of run ${id}` } } },
      { seq: n + 2, at: "2026-11-20T10:01:30Z", kind: "state", body: { from: "running", to: "done" } },
    );
    r.state = "done";
    r.output = `output of run ${id}`;
    r.spend = 0.25;
  };
  const dispatched = () => runs.size;
  return { call, finish, dispatched };
}

function crewSetup(answer: () => { ok: true } | { ok: false; message: string }) {
  const hub = crewHub();
  const crew = crewOf({ slug: "lumen", name: "Lumen" });
  const passing: GateResult[] = GATES.map((g) => ({ key: g.key, label: g.label, passed: true, detail: "ok" }));
  const facts: CampaignFacts = { angleTotal: async () => 31, brief: async () => "Context: spring launch.", brain: async () => ({ banned: [], standards: [] }), gates: async () => passing };
  const mem = memStore(initialCrewState({ id: "c-1", title: "Spring", sop: "key-visual" }, crew), initialCrewInternal());
  const checked: { agent: string | null; login: string | null }[] = [];
  const recorded: Parameters<CrewBudget["record"]>[0][] = [];
  const budget: CrewBudget = {
    check: async (by) => {
      checked.push(by);
      return answer();
    },
    record: async (r) => {
      recorded.push(r);
    },
  };
  let n = 0;
  const runtime = new CrewRuntime({ store: mem.store, hub: hub.call, project: "lumen-studio", crew, facts, budget, now: () => 1_700_000_000_000, newRunId: () => `run-${++n}` });
  return { hub, mem, runtime, checked, recorded };
}

describe("the crew under a budget", () => {
  it("records each hub run in the ledger as who started the crew, and stops at a budget's limit", async () => {
    let answer: { ok: true } | { ok: false; message: string } = { ok: true };
    const t = crewSetup(() => answer);
    await t.runtime.start({ by: "linh.tran" });
    expect(t.checked[0]).toEqual({ agent: null, login: "linh.tran" });
    expect(t.checked.some((c) => c.agent === "lumen-lead" && c.login === "linh.tran")).toBe(true);
    expect(t.hub.dispatched()).toBe(1);
    answer = { ok: false, message: "the person budget Linh Tran spent 50.00 USD of 50.00 USD this month: new spending is blocked at the limit" };
    t.hub.finish(1);
    await t.runtime.sync();
    expect(t.recorded.at(-1)).toEqual({ runId: 1, agent: "lumen-lead", title: expect.any(String), costUsd: 0.25, login: "linh.tran" });
    expect(t.mem.state().crew).toMatchObject({ status: "stopped", stopReason: "budget" });
    expect(t.mem.log.find((e) => e.type === EventType.RUN_ERROR)).toMatchObject({ code: "budget", message: expect.stringContaining("person budget") });
    expect(t.hub.dispatched()).toBe(1);
  });

  it("refuses a start or a resume at the limit", async () => {
    const t = crewSetup(() => ({ ok: false, message: "the workspace budget workspace spent 900.00 USD of 900.00 USD this month" }));
    await expect(t.runtime.start({ by: "linh.tran" })).rejects.toMatchObject({ status: 409, message: expect.stringContaining("workspace budget") });
    expect(t.mem.state().crew.status).toBe("idle");
    expect(t.hub.dispatched()).toBe(0);
  });
});

// Every budgets route checks the session, then the budget permission, before it reads or writes; asking for an
// overrun is the one any signed-in person may do.

describe("the budgets routes", () => {
  const root = "src/app/api/budgets";
  const files = (dir: string): string[] => readdirSync(dir).flatMap((f) => (statSync(join(dir, f)).isDirectory() ? files(join(dir, f)) : [join(dir, f)]));

  it("check the budget permission with refuseWithout in every handler", () => {
    const found = files(root).filter((f) => f.endsWith("route.ts"));
    expect(found.length).toBe(4);
    for (const f of found) {
      const src = readFileSync(f, "utf8");
      const handlers = src.match(/export async function (GET|POST|PUT|PATCH|DELETE)/g) ?? [];
      expect(handlers.length, f).toBeGreaterThan(0);
      expect(src.match(/guardSignedIn\(req\)/g)?.length, f).toBe(handlers.length);
      if (f === join(root, "overruns/route.ts")) continue;
      expect(src.match(/refuseWithout\(guard\.session, "budget", /g)?.length, f).toBe(handlers.length);
    }
  });

  it("answer 401 signed out, before any read", async () => {
    h.session = null;
    const get = new Request("https://app.test/api/budgets", { headers: { host: "app.test" } });
    expect((await (await import("@/app/api/budgets/route")).GET(get)).status).toBe(401);
    expect((await (await import("@/app/api/budgets/ledger/route")).GET(get)).status).toBe(401);
  });
});

// The store on PostgreSQL.

const admin = process.env.TEST_DATABASE_URL;
const scratch = `cw_test_${randomUUID().replace(/-/g, "").slice(0, 12)}`;

describe.skipIf(!admin)("budgets on PostgreSQL", () => {
  let adminPool: Pool;
  const db = () => drizzle(h.pool!, { schema });
  const ids: Record<string, string> = {};
  const store = () => import("@/lib/budgets/store");
  const boss = { id: null, login: "mai.hoang", name: "Mai Hoang", role: "admin" as const, status: "active" as const };
  const linh = { id: null, login: "linh.tran", name: "Linh Tran", role: "author" as const, status: "active" as const };
  const now = () => new Date();
  const emitted: { campaign: string; events: AGUIEvent[] }[] = [];
  const emit = async (campaign: string, events: AGUIEvent[]) => {
    emitted.push({ campaign, events });
  };
  const spend = (costUsd: number, extra: Partial<typeof schema.connectorCalls.$inferInsert> = {}) =>
    db()
      .insert(schema.connectorCalls)
      .values({ connector: "firefly", model: "image4_standard", slot: "visual.key_visual", spaceId: ids.space!, campaignId: ids.campaign!, status: "ok", mode: "live", costUsd, createdBy: "linh.tran", ...extra });
  const req = (method: string, path: string, body?: unknown) =>
    new Request(`https://app.test${path}`, { method, headers: { host: "app.test", ...(method === "GET" ? {} : { origin: "https://app.test" }) }, body: body === undefined ? undefined : JSON.stringify(body) });

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    h.pool = new Pool({ connectionString: url.toString(), max: 4 });
    // The scratch database is dropped WITH (FORCE) at the end: a client still closing then hears the server's
    // termination, which is no failure of the test.
    h.pool.on("error", () => undefined);
    await migrate(drizzle(h.pool), { migrationsFolder: "drizzle" });
    const [s] = await db().insert(schema.spaces).values({ slug: "northwind-retail", name: "Northwind Retail", hubProject: "lumen-retail" }).returning();
    ids.space = s!.id;
    for (const [login, name, role] of [
      ["mai.hoang", "Mai Hoang", "admin"],
      ["linh.tran", "Linh Tran", "author"],
    ] as const) {
      const [m] = await db().insert(schema.members).values({ hubLogin: login, displayName: name, workspaceRole: role }).returning();
      ids[login] = m!.id;
    }
    const [c] = await db().insert(schema.campaigns).values({ spaceId: ids.space, title: "Spring card launch", sop: "key-visual", createdBy: ids["linh.tran"]! }).returning();
    ids.campaign = c!.id;
  }, 60_000);

  afterAll(async () => {
    await h.pool?.end();
    h.pool = null;
    await adminPool?.query(`DROP DATABASE IF EXISTS ${scratch} WITH (FORCE)`);
    await adminPool?.end();
  });

  beforeEach(async () => {
    emitted.length = 0;
    for (const t of [schema.budgetAlerts, schema.budgetOverruns, schema.budgets, schema.hubRunSpend, schema.connectorCalls, schema.connectorSettings, schema.connectorRoutes]) await db().delete(t);
  });

  it("keeps the connector and agent caps as the monthly budgets of their levels, written from either side", async () => {
    const { listBudgets, saveBudget, deleteBudget } = await store();
    await db().insert(schema.connectorSettings).values({ connector: "firefly", monthlyCapUsd: 100, updatedBy: "mai.hoang" });
    expect((await listBudgets(db())).filter((b) => b.level === "connector")).toEqual([
      { level: "connector", subject: "firefly", period: "month", limitUsd: 100, thresholds: [50, 80, 100], atLimit: "block", source: "connector" },
    ]);
    await saveBudget(db(), boss, { level: "connector", subject: "firefly", period: "month", limitUsd: 60, thresholds: [75, 100], atLimit: "ask" });
    const [cap] = await db().select().from(schema.connectorSettings).where(eq(schema.connectorSettings.connector, "firefly"));
    expect(cap!.monthlyCapUsd).toBe(60);
    expect((await listBudgets(db())).filter((b) => b.level === "connector")).toEqual([
      { level: "connector", subject: "firefly", period: "month", limitUsd: 60, thresholds: [75, 100], atLimit: "ask", source: "connector" },
    ]);
    await saveBudget(db(), boss, { level: "agent", subject: "visual.key_visual", period: "month", limitUsd: 20, thresholds: [50, 80, 100], atLimit: "block" });
    const [route] = await db().select().from(schema.connectorRoutes).where(eq(schema.connectorRoutes.slot, "visual.key_visual"));
    expect(route!.monthlyCapUsd).toBe(20);
    expect((await listBudgets(db())).find((b) => b.level === "agent")).toMatchObject({ subject: "visual.key_visual", limitUsd: 20, source: "route" });
    await deleteBudget(db(), boss, { level: "connector", subject: "firefly", period: "month" });
    const [cleared] = await db().select().from(schema.connectorSettings).where(eq(schema.connectorSettings.connector, "firefly"));
    expect(cleared!.monthlyCapUsd).toBeNull();
    expect((await listBudgets(db())).some((b) => b.level === "connector")).toBe(false);
    const audits = await db().select().from(schema.auditLog).where(eq(schema.auditLog.category, "budget"));
    expect(audits.map((a) => a.action)).toEqual(expect.arrayContaining(["budget.set", "budget.delete"]));
  });

  it("counts connector calls and hub runs into the budgets they match, in the period", async () => {
    const { spentIn, recordHubRun } = await store();
    await spend(4);
    await spend(1, { status: "pending" });
    await spend(9, { status: "failed" });
    await spend(3, { createdAt: new Date(periodStart("month", now()).getTime() - 1000) });
    await recordHubRun(db(), { project: "lumen-retail", runId: 7, spaceId: ids.space!, campaignId: ids.campaign!, agent: "lumen-lead", title: "brief", login: "linh.tran", costUsd: 0.25 });
    await recordHubRun(db(), { project: "lumen-retail", runId: 7, spaceId: ids.space!, campaignId: ids.campaign!, agent: "lumen-lead", title: "brief", login: "linh.tran", costUsd: 0.5 });
    const at = now();
    expect(await spentIn(db(), { level: "workspace", subject: "", period: "month" }, at)).toBe(5.5);
    expect(await spentIn(db(), { level: "campaign", subject: ids.campaign!, period: "month" }, at)).toBe(5.5);
    expect(await spentIn(db(), { level: "person", subject: "linh.tran", period: "month" }, at)).toBe(5.5);
    expect(await spentIn(db(), { level: "connector", subject: "firefly", period: "month" }, at)).toBe(5);
    expect(await spentIn(db(), { level: "connector", subject: "hub", period: "month" }, at)).toBe(0.5);
    expect(await spentIn(db(), { level: "agent", subject: "lumen-lead", period: "month" }, at)).toBe(0.5);
  });

  it("files one overrun request under the ask rule, and an approval by someone else raises the limit", async () => {
    const { saveBudget, pgBudgetGate, decideOverrun, budgetViews } = await store();
    await saveBudget(db(), boss, { level: "campaign", subject: ids.campaign!, period: "month", limitUsd: 10, thresholds: [50, 80, 100], atLimit: "ask" });
    await spend(9.5);
    const gate = pgBudgetGate(db(), emit, now);
    const s: SpendScope = { spaceId: ids.space!, campaignId: ids.campaign!, login: "linh.tran", connector: "firefly", agent: "visual.key_visual" };
    expect(await gate.check(s, 0.04)).toEqual({ ok: true });
    const first = await gate.check(s, 1.2);
    expect(first).toMatchObject({ ok: false, action: "ask", reason: "budget", message: expect.stringContaining("waits for an overrun approval (1.00 USD asked)") });
    const again = await gate.check(s, 1.2);
    expect(again).toMatchObject({ ok: false, requestId: first.ok ? null : first.requestId, message: expect.stringContaining("waits for an answer") });
    const open = await db().select().from(schema.budgetOverruns);
    expect(open).toHaveLength(1);
    expect(open[0]).toMatchObject({ requestedBy: "linh.tran", amountUsd: 1, status: "open" });
    await expect(decideOverrun(db(), linh, open[0]!.id, true)).rejects.toMatchObject({ status: 403 });
    expect(await decideOverrun(db(), boss, open[0]!.id, true, 5)).toMatchObject({ status: "approved", amountUsd: 5, decidedBy: "mai.hoang" });
    await expect(decideOverrun(db(), boss, open[0]!.id, false)).rejects.toMatchObject({ status: 409 });
    expect(await gate.check(s, 1.2)).toEqual({ ok: true });
    const [view] = (await budgetViews(db(), "month", now())).filter((b) => b.level === "campaign");
    expect(view).toMatchObject({ name: "Spring card launch", spentUsd: 9.5, grantedUsd: 5, percent: 63, requests: [{ status: "approved", requester: "Linh Tran" }] });
  });

  it("blocks under the block rule, even where a narrower budget would ask", async () => {
    const { saveBudget, pgBudgetGate } = await store();
    await saveBudget(db(), boss, { level: "workspace", subject: "", period: "month", limitUsd: 5, thresholds: [100], atLimit: "block" });
    await saveBudget(db(), boss, { level: "person", subject: "linh.tran", period: "month", limitUsd: 5, thresholds: [100], atLimit: "ask" });
    await spend(5);
    const r = await pgBudgetGate(db(), emit, now).check({ spaceId: ids.space!, campaignId: null, login: "linh.tran", connector: "hub", agent: null }, 0);
    expect(r).toMatchObject({ ok: false, action: "block", reason: "budget", requestId: null, budget: { level: "workspace" }, message: expect.stringContaining("blocked at the limit") });
    expect(await db().select().from(schema.budgetOverruns)).toHaveLength(0);
  });

  it("alerts each threshold once per period, into the campaign's thread", async () => {
    const { saveBudget, pgBudgetGate, recentAlerts } = await store();
    await saveBudget(db(), boss, { level: "space", subject: ids.space!, period: "month", limitUsd: 10, thresholds: [50, 80, 100], atLimit: "block" });
    const gate = pgBudgetGate(db(), emit, now);
    const s: SpendScope = { spaceId: ids.space!, campaignId: ids.campaign!, login: "linh.tran", connector: "firefly", agent: null };
    await spend(4);
    await gate.spent(s);
    expect(emitted).toHaveLength(0);
    await spend(4.5);
    await gate.spent(s);
    await gate.spent(s);
    expect(emitted).toHaveLength(1);
    expect(emitted[0]).toMatchObject({ campaign: ids.campaign, events: [{ type: "CUSTOM", name: "evo.budget_alert", value: { level: "space", name: "Northwind Retail", threshold: 80, spentUsd: 8.5, limitUsd: 10 } }] });
    expect((await recentAlerts(db())).map((a) => a.threshold)).toEqual([80, 50]);
    await spend(2);
    await gate.spent(s);
    expect(emitted.map((e) => (e.events[0] as { value: { threshold: number } }).value.threshold)).toEqual([80, 100]);
  });

  it("lists the ledger's calls and runs of the period, newest first, filtered by kind", async () => {
    const { ledgerRows, recordHubRun } = await store();
    await spend(0.04);
    await recordHubRun(db(), { project: "lumen-retail", runId: 9, spaceId: ids.space!, campaignId: ids.campaign!, agent: "lumen-copywriter", title: "copy", login: null, costUsd: 0.5 });
    const all = await ledgerRows(db(), { period: "month", at: now() });
    expect(all.map((r) => [r.kind, r.connector, r.campaign, r.person, r.costUsd])).toEqual([
      ["run", "hub", "Spring card launch", null, 0.5],
      ["call", "firefly", "Spring card launch", "Linh Tran", 0.04],
    ]);
    expect((await ledgerRows(db(), { period: "month", at: now(), kind: "call" })).map((r) => r.kind)).toEqual(["call"]);
    expect(groupLedger(all, "person").map((t) => [t.label, t.costUsd])).toEqual([
      ["-", 0.5],
      ["Linh Tran", 0.04],
    ]);
  });

  it("refuses a person without the budget permission on every route, and serves who holds it", async () => {
    const budgetsRoute = await import("@/app/api/budgets/route");
    const ledgerRoute = await import("@/app/api/budgets/ledger/route");
    const decide = await import("@/app/api/budgets/overruns/[id]/route");
    const ask = await import("@/app/api/budgets/overruns/route");
    h.session = { token: "t", login: "linh.tran", admin: false, expiresAt: "" };
    expect((await budgetsRoute.GET(req("GET", "/api/budgets"))).status).toBe(403);
    expect((await budgetsRoute.PUT(req("PUT", "/api/budgets", { level: "workspace", period: "month", limitUsd: 1, atLimit: "block" }))).status).toBe(403);
    expect((await ledgerRoute.GET(req("GET", "/api/budgets/ledger?format=csv"))).status).toBe(403);
    expect((await decide.POST(req("POST", "/x", { approve: true }), { params: Promise.resolve({ id: randomUUID() }) } as never)).status).toBe(403);
    const refusals = await db().select().from(schema.auditLog).where(and(eq(schema.auditLog.action, "permission.budget"), eq(schema.auditLog.result, "bad")));
    expect(refusals).toHaveLength(4);

    h.session = { token: "t", login: "mai.hoang", admin: false, expiresAt: "" };
    expect((await budgetsRoute.PUT(req("PUT", "/api/budgets", { level: "workspace", period: "month", limitUsd: 50, thresholds: [101], atLimit: "block" }))).status).toBe(400);
    expect((await budgetsRoute.PUT(req("PUT", "/api/budgets", { level: "campaign", subject: randomUUID(), period: "month", limitUsd: 50, atLimit: "block" }))).status).toBe(404);
    expect((await budgetsRoute.PUT(req("PUT", "/api/budgets", { level: "workspace", period: "month", limitUsd: 50, thresholds: [80], atLimit: "ask" }))).status).toBe(200);
    const got = (await (await budgetsRoute.GET(req("GET", "/api/budgets?period=month"))).json()) as { budgets: { level: string; limitUsd: number; thresholds: number[] }[]; subjects: { campaign: { name: string }[] } };
    expect(got.budgets.filter((b) => b.level === "workspace")).toEqual([expect.objectContaining({ limitUsd: 50, thresholds: [80, 100] })]);
    expect(got.budgets.some((b) => b.level === "agent")).toBe(true);
    expect(got.subjects.campaign.map((c) => c.name)).toEqual(["Spring card launch"]);

    h.session = { token: "t", login: "linh.tran", admin: false, expiresAt: "" };
    const asked = await ask.POST(req("POST", "/api/budgets/overruns", { level: "workspace", period: "month", amountUsd: 12.3, reason: "launch week" }));
    expect(asked.status).toBe(201);
    expect((await ask.POST(req("POST", "/api/budgets/overruns", { level: "workspace", period: "month", amountUsd: 5, reason: "again" }))).status).toBe(409);
    const { id } = (await asked.json()) as { id: string };

    h.session = { token: "t", login: "mai.hoang", admin: false, expiresAt: "" };
    expect((await decide.POST(req("POST", "/x", { approve: false }), { params: Promise.resolve({ id }) } as never)).status).toBe(200);
    await spend(1);
    const csv = await ledgerRoute.GET(req("GET", "/api/budgets/ledger?period=month&format=csv&group=connector"));
    expect(csv.headers.get("content-type")).toContain("text/csv");
    expect(await csv.text()).toBe("connector,calls,runs,cost_usd\r\nfirefly,1,0,1.000000\r\n");
    const exports = await db().select().from(schema.auditLog).where(eq(schema.auditLog.action, "ledger.export"));
    expect(exports).toHaveLength(1);
  });

  it("sums the ledger's totals over every row of the period, however many the screen lists", async () => {
    const { ledgerRows, ledgerTotals, LEDGER_SHOWN } = await store();
    const many = LEDGER_SHOWN + 100;
    await db()
      .insert(schema.connectorCalls)
      .values(Array.from({ length: many }, () => ({ connector: "firefly", model: "image4_standard", slot: "visual.key_visual", spaceId: ids.space!, campaignId: ids.campaign!, status: "ok", mode: "live", costUsd: 1, createdBy: "linh.tran" })));
    const f = { period: "month" as const, at: now() };
    expect(await ledgerRows(db(), f)).toHaveLength(LEDGER_SHOWN);
    expect(await ledgerRows(db(), { ...f, limit: null })).toHaveLength(many);
    expect(await ledgerTotals(db(), f, "connector")).toEqual([{ key: "firefly", label: "firefly", calls: many, runs: 0, costUsd: many }]);
    expect(await ledgerTotals(db(), f, "campaign")).toEqual([{ key: ids.campaign, label: "Spring card launch", calls: many, runs: 0, costUsd: many }]);
    expect(await ledgerTotals(db(), f, "person")).toEqual([{ key: "linh.tran", label: "Linh Tran", calls: many, runs: 0, costUsd: many }]);
    expect(await ledgerTotals(db(), { ...f, kind: "run" }, "connector")).toEqual([]);

    const ledgerRoute = await import("@/app/api/budgets/ledger/route");
    h.session = { token: "t", login: "mai.hoang", admin: false, expiresAt: "" };
    const shown = (await (await ledgerRoute.GET(req("GET", "/api/budgets/ledger?period=month"))).json()) as { rows: unknown[]; totals: { agent: { calls: number; costUsd: number }[] } };
    expect(shown.rows).toHaveLength(LEDGER_SHOWN);
    expect(shown.totals.agent).toEqual([expect.objectContaining({ calls: many, costUsd: many })]);
    const csv = await (await ledgerRoute.GET(req("GET", "/api/budgets/ledger?period=month&format=csv"))).text();
    expect(csv.split("\r\n").filter(Boolean)).toHaveLength(many + 1);
  }, 30_000);

  it("books a composer's hub task run and reads what it spent from the hub until it ends", async () => {
    const { recordSentRun, settleHubRuns, spentIn, COMPOSER_AGENT } = await store();
    await recordSentRun(db(), { project: "lumen-retail", runId: 41, spaceId: ids.space!, campaignId: ids.campaign!, title: "Creative desk: execute", login: "linh.tran" });
    const answers: Record<string, unknown>[] = [{ state: "running", spend: { cost_usd: 0.3 } }, { state: "done", spend: { cost_usd: 0.8 } }];
    const asked: string[] = [];
    const hub = async (path: string) => {
      asked.push(path);
      const a = answers.shift();
      return a ? new Response(JSON.stringify(a), { status: 200 }) : new Response("{}", { status: 403 });
    };
    const row = async () => (await db().select().from(schema.hubRunSpend))[0]!;
    expect(await row()).toMatchObject({ agent: COMPOSER_AGENT, costUsd: 0, settled: false });
    await settleHubRuns(db(), hub, ids.campaign!);
    expect(await row()).toMatchObject({ costUsd: 0.3, settled: false });
    await settleHubRuns(db(), hub);
    expect(await row()).toMatchObject({ costUsd: 0.8, settled: true });
    await settleHubRuns(db(), hub);
    expect(asked).toEqual(["/v1/projects/lumen-retail/runs/41", "/v1/projects/lumen-retail/runs/41"]);
    expect(await spentIn(db(), { level: "connector", subject: "hub", period: "month" }, now())).toBe(0.8);
    expect(await spentIn(db(), { level: "campaign", subject: ids.campaign!, period: "month" }, now())).toBe(0.8);

    // A run the caller cannot read stays open, at the figure it had.
    await recordSentRun(db(), { project: "lumen-retail", runId: 42, spaceId: ids.space!, campaignId: ids.campaign!, title: "Creative desk: execute", login: "linh.tran" });
    await settleHubRuns(db(), hub, ids.campaign!);
    const [open] = await db().select().from(schema.hubRunSpend).where(eq(schema.hubRunSpend.runId, 42));
    expect(open).toMatchObject({ costUsd: 0, settled: false });
  });

  it("answers 404 to an overrun request that names a campaign that does not exist", async () => {
    const { saveBudget } = await store();
    const ask = await import("@/app/api/budgets/overruns/route");
    await saveBudget(db(), boss, { level: "workspace", subject: "", period: "month", limitUsd: 5, thresholds: [100], atLimit: "ask" });
    h.session = { token: "t", login: "linh.tran", admin: false, expiresAt: "" };
    const res = await ask.POST(req("POST", "/api/budgets/overruns", { level: "workspace", period: "month", amountUsd: 3, reason: "launch week", campaignId: randomUUID() }));
    expect(res.status).toBe(404);
    expect(await db().select().from(schema.budgetOverruns)).toHaveLength(0);
  });
});
