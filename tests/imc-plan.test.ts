import { randomUUID } from "node:crypto";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { ImcPlanDoc } from "@/components/thread/ImcPlanDoc";
import type { Db } from "@/db/client";
import * as schema from "@/db/schema";
import { Markdown } from "@/components/ui/Markdown";
import { PrefsProvider } from "@/components/ui/PrefsProvider";
import { eventsOf, type ThreadRecord, type ThreadStore } from "@/lib/agui/store";
import { SOP_KEYS, sopOf } from "@/lib/create/flow";
import { IMC_SOP, IMC_TASKS, ImcPlanSchema, answerJson, assembleImcPlan, budgetCheck, imcFileName, imcMarkdown, imcPlanOf, unsourcedClaims, type ImcPlan } from "@/lib/create/imc";
import { saveImcPlan, saveStep } from "@/lib/create/store";
import { planCampaign, validatePlan } from "@/lib/crew/plan";
import { crewOf } from "@/lib/crew/profiles";
import { CrewRuntime, initialCrewInternal, initialCrewState, type CrewBudget, type CrewInternal, type CrewState } from "@/lib/crew/runtime";
import { DEFAULT_PREFS } from "@/lib/prefs";
import { GATES } from "@/lib/review/gates";

// The preferences provider asks for the router: none is mounted when a component renders here.
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh() {}, push() {}, replace() {} }) }));

// The "IMC plan" SOP: the crew researches the market and the competitors on the web with sources, proposes the
// channels, allocates the media budget and sets the KPIs; the app assembles the answers into one structured plan for
// the Research step, marks every claim no source backs, and shows and exports the plan as Markdown.

const ANSWERS: Record<string, string> = {
  "research-market": [
    "## Market\nDigital payments keep growing among young urban customers.",
    "```json",
    JSON.stringify({
      sources: [
        { id: "s1", title: "Payments report 2026", url: "https://example.org/payments-2026", publisher: "Example Research", date: "2026-03-01" },
        { id: "s2", title: "A page with no link", url: "javascript:alert(1)", publisher: "Nobody", date: "2026-01-01" },
      ],
      market: [
        { text: "Card payments grew 18% a year | in cities", sources: ["s1"] },
        { text: "Young customers switch banks for the app", sources: ["s2"] },
        { text: "Rates matter less than fees", sources: [] },
      ],
    }),
    "```",
  ].join("\n"),
  "research-competitors": [
    "Two banks lead the young segment.",
    "```json",
    JSON.stringify({
      sources: [
        { id: "s1", title: "Rival launches a travel card", url: "https://news.example.com/rival-travel-card", publisher: "Example News", date: "2026-05-12" },
        { id: "s9", title: "Payments report 2026 (again)", url: "https://example.org/payments-2026/", publisher: "Example Research", date: "2026-03-01" },
      ],
      competitors: [
        { name: "Rival Bank", positioning: "Travel and cashback", claims: [{ text: "Runs a travel card campaign on social", sources: ["s1"] }, { text: "Leads on cashback", sources: ["s9"] }] },
        { name: "Other Bank", positioning: "Low fees", claims: [{ text: "Cut transfer fees to zero", sources: [] }] },
      ],
    }),
    "```",
  ].join("\n"),
  channels: '```json\n{"channels": [{"name": "Social", "role": "Reach and talk", "phase": "Launch"}, {"name": "Search", "role": "Capture intent", "phase": "Sustain"}]}\n```',
  budget:
    'Budget below.\n```json\n{"budget": {"total": "5,000,000,000", "currency": "vnd", "allocations": [{"channel": "Social", "phase": "Launch", "amount": 3000000000}, {"channel": "Search", "phase": "Sustain", "amount": "2000000000"}]}}\n```',
  kpis: '```json\n{"kpis": [{"name": "Reach", "target": 4000000, "unit": "people", "channel": "Social"}, {"name": "Card sign-ups", "target": "12000", "unit": "cards", "channel": "Search"}, {"name": "No target", "unit": "x"}]}\n```',
  "imc-plan": "# Plan\nThe whole plan.\n```json\n" + JSON.stringify({ summary: "Win young urban customers with a travel-free, fee-led story." }) + "\n```",
};

function memStore(state: CrewState, internal: CrewInternal) {
  let rec: ThreadRecord<CrewState, CrewInternal> = { id: "thread-imc", seq: 0, state, internal };
  const store: ThreadStore<CrewState, CrewInternal> = {
    async read() {
      return structuredClone(rec);
    },
    async write(fn) {
      await Promise.resolve();
      const cur = structuredClone(rec);
      const change = fn(cur);
      const events = eventsOf(rec.state, change.state, change.events);
      rec = { id: rec.id, seq: rec.seq + events.length, state: change.state ?? rec.state, internal: change.internal ?? rec.internal };
      return change.result;
    },
  };
  return { store, state: () => rec.state };
}

/** The hub's routes the crew calls, in memory: every run answers with the task's canned output. */
function fakeHub() {
  const calls: { method: string; path: string; body: Record<string, unknown> | undefined }[] = [];
  const runs = new Map<number, { task: string; state: string; output: string | null }>();
  let next = 1;
  const p = "/v1/projects/lumen-studio";
  const call = async (path: string, init: RequestInit): Promise<Response> => {
    const method = init.method ?? "GET";
    const body = typeof init.body === "string" && init.body ? (JSON.parse(init.body) as Record<string, unknown>) : undefined;
    calls.push({ method, path, body });
    if (method === "POST" && path === `${p}/dlp/inspect`) {
      const text = String(body!.text);
      return Response.json({ mode: "redact", blocked: false, text: text.replace(/4111 1111 1111 1111/g, "[card]"), findings: [] });
    }
    if (method === "POST" && path === `${p}/task-runs`) {
      const id = next++;
      runs.set(id, { task: String((body!.input as { task: string }).task), state: "running", output: null });
      return Response.json({ task_id: 900 + id, run_id: id, attempt: 1, state: "queued" });
    }
    let m = path.match(/\/task-runs\/(\d+)$/);
    if (m) {
      const id = Number(m[1]) - 900;
      const r = runs.get(id)!;
      return Response.json({ task_id: 900 + id, run_id: id, state: r.state, output: r.output });
    }
    m = path.match(/\/runs\/(\d+)\/events\?after=(\d+)$/);
    if (m) {
      const r = runs.get(Number(m[1]))!;
      return Response.json({ state: r.state, events: [], more: false });
    }
    m = path.match(/\/runs\/(\d+)\/tool-stats$/);
    if (m) return Response.json({ tools: [{ "gen_ai.tool.name": "WebSearch", calls: 2, errors: 0 }] });
    m = path.match(/\/runs\/(\d+)$/);
    if (m) {
      const r = runs.get(Number(m[1]))!;
      return Response.json({ id: Number(m[1]), state: r.state, spend: { cost_usd: 0.25 }, started_at: "2026-11-20T10:00:00Z", finished_at: r.state === "running" ? null : "2026-11-20T10:01:00Z" });
    }
    return Response.json({ error: "no route" }, { status: 404 });
  };
  const finishAll = () => {
    for (const r of runs.values()) {
      if (r.state !== "running") continue;
      r.state = "done";
      r.output = ANSWERS[r.task] ?? `answer of ${r.task}`;
    }
  };
  return { call, calls, runs, finishAll, running: () => [...runs.values()].some((r) => r.state === "running") };
}

const crew = crewOf({ slug: "lumen", name: "Lumen" });

function fullPlan(): ImcPlan {
  return assembleImcPlan(Object.fromEntries(IMC_TASKS.map((k) => [k, ANSWERS[k]!])));
}

describe("the IMC plan SOP", () => {
  it("is a standard SOP whose deliverable is the plan's text", () => {
    expect(IMC_SOP).toBe("imc-plan");
    expect(SOP_KEYS).toContain("imc-plan");
    expect(sopOf("imc-plan")).toMatchObject({ label: "IMC plan", formats: ["pr"] });
  });

  it("plans research, competitors, channels, budget, KPIs and the plan, none of them behind the angle", () => {
    const plan = planCampaign("imc-plan");
    expect(validatePlan(plan)).toBeNull();
    expect(plan.map((t) => t.key)).toEqual(["brief", "research-market", "research-competitors", "compliance-review", "channels", "budget", "kpis", "imc-plan"]);
    expect(plan.every((t) => !t.needsAngle)).toBe(true);
    for (const k of IMC_TASKS) expect(plan.find((t) => t.key === k)?.instructions).toMatch(/```json/);
    expect(plan.find((t) => t.key === "research-market")?.instructions).toMatch(/"title".*"url".*"publisher".*"date"/);
    expect(plan.find((t) => t.key === "imc-plan")!.dependsOn).toEqual(expect.arrayContaining(["research-market", "research-competitors", "channels", "budget", "kpis"]));
  });

  it("gives the role that researches the `web` tool in its hub profile", () => {
    const researcher = planCampaign("imc-plan").find((t) => t.key === "research-market")!.role;
    const member = crew.find((m) => m.role === researcher)!;
    expect(member.permissions.tool).toEqual({ mode: "allowlist", allow: expect.arrayContaining(["web"]) });
    expect(planCampaign("imc-plan").find((t) => t.key === "research-competitors")!.role).toBe(researcher);
  });
});

describe("assembling the plan", () => {
  it("keeps the sources with title, URL, publisher and date, one per URL, and maps each answer's ids to them", () => {
    const plan = fullPlan();
    expect(ImcPlanSchema.safeParse(plan).success).toBe(true);
    expect(plan.sources).toEqual([
      { id: "s1", title: "Payments report 2026", url: "https://example.org/payments-2026", publisher: "Example Research", date: "2026-03-01" },
      { id: "s2", title: "Rival launches a travel card", url: "https://news.example.com/rival-travel-card", publisher: "Example News", date: "2026-05-12" },
    ]);
    expect(plan.competitors[0]).toMatchObject({ name: "Rival Bank", positioning: "Travel and cashback" });
    expect(plan.competitors[0]!.claims.map((c) => c.sources)).toEqual([["s2"], ["s1"]]);
    expect(plan.channels).toEqual([
      { name: "Social", role: "Reach and talk", phase: "Launch" },
      { name: "Search", role: "Capture intent", phase: "Sustain" },
    ]);
    expect(plan.budget).toEqual({
      total: 5_000_000_000,
      currency: "VND",
      allocations: [
        { channel: "Social", phase: "Launch", amount: 3_000_000_000 },
        { channel: "Search", phase: "Sustain", amount: 2_000_000_000 },
      ],
    });
    expect(budgetCheck(plan.budget!)).toEqual({ allocated: 5_000_000_000, gap: 0 });
    expect(plan.kpis).toEqual([
      { name: "Reach", target: 4_000_000, unit: "people", channel: "Social" },
      { name: "Card sign-ups", target: 12_000, unit: "cards", channel: "Search" },
    ]);
    expect(plan.summary).toMatch(/fee-led/);
    expect(plan.from).toEqual([...IMC_TASKS]);
  });

  it("marks a claim with no source, or only an unusable one, and keeps it", () => {
    const plan = fullPlan();
    expect(plan.market.map((c) => [c.text.slice(0, 20), c.unsourced])).toEqual([
      ["Card payments grew 1", false],
      ["Young customers swit", true],
      ["Rates matter less th", true],
    ]);
    expect(unsourcedClaims(plan)).toEqual([
      { where: "market", text: "Young customers switch banks for the app" },
      { where: "market", text: "Rates matter less than fees" },
      { where: "Other Bank", text: "Cut transfer fees to zero" },
    ]);
  });

  it("lets the plan's own task correct a section, citing the crew's sources by the plan's ids", () => {
    const plan = assembleImcPlan({
      ...ANSWERS,
      "imc-plan": "```json\n" + JSON.stringify({ summary: "S", market: [{ text: "Corrected claim", sources: ["s1"] }, { text: "Guess", sources: ["s7"] }] }) + "\n```",
    });
    expect(plan.market).toEqual([
      { text: "Corrected claim", sources: ["s1"], unsourced: false },
      { text: "Guess", sources: [], unsourced: true },
    ]);
  });

  it("reads the last json block of an answer, or the bare object, and survives an answer with none", () => {
    expect(answerJson('a\n```json\n{"a": 1}\n```\nb\n```json\n{"b": 2}\n```')).toEqual({ b: 2 });
    expect(answerJson('Here: {"kpis": []} done')).toEqual({ kpis: [] });
    expect(answerJson("no json here")).toBeNull();
    const plan = assembleImcPlan({ "research-market": "Only prose, no data.", "imc-plan": "The plan in prose." });
    expect(plan).toMatchObject({ market: [], sources: [], summary: "The plan in prose.", from: ["research-market", "imc-plan"] });
  });

  it("reads the plan of a step payload only when it has the plan's shape", () => {
    expect(imcPlanOf({ imcPlan: fullPlan() })).toEqual(fullPlan());
    expect(imcPlanOf({ imcPlan: { version: 1, sources: "x" } })).toBeNull();
    expect(imcPlanOf({ notes: "n" })).toBeNull();
  });
});

describe("the plan on the desk", () => {
  it("is Markdown with tables, links to the sources, the list of sources and the marked claims", () => {
    const md = imcMarkdown(fullPlan(), { title: "Spring launch" });
    expect(md).toMatch(/^# IMC plan: Spring launch/);
    expect(md).toContain("- Card payments grew 18% a year \\| in cities [[1]](https://example.org/payments-2026)");
    expect(md).toContain("- Young customers switch banks for the app **[no source]**");
    expect(md).toContain("| Channel | Role | Phase |\n| --- | --- | --- |\n| Social | Reach and talk | Launch |");
    expect(md).toContain("| Social | Launch | 3,000,000,000 | 60% |");
    expect(md).toContain("| Card sign-ups | 12,000 | cards | Search |");
    expect(md).toContain("1. [Payments report 2026](https://example.org/payments-2026), Example Research, 2026-03-01");
    expect(md).toContain("2. [Rival launches a travel card](https://news.example.com/rival-travel-card), Example News, 2026-05-12");
    expect(md).not.toContain("javascript:");
  });

  it("renders the tables and the links of the plan", () => {
    const html = renderToStaticMarkup(createElement(Markdown, { text: imcMarkdown(fullPlan()), paper: true }));
    expect(html).toContain("<table");
    expect(html).toContain('<a href="https://example.org/payments-2026" target="_blank" rel="noopener noreferrer"');
    expect(html).toContain("<ol");
  });

  it("shows the plan with its export buttons and says what lacks a source", () => {
    const html = renderToStaticMarkup(
      createElement(PrefsProvider, { initial: { ...DEFAULT_PREFS, locale: "en" }, login: null, children: createElement(ImcPlanDoc, { plan: fullPlan(), title: "Spring" }) }),
    );
    expect(html).toContain("Export Markdown");
    expect(html).toContain("Export JSON");
    expect(html).toContain("3 claims cite no source");
    expect(html).toContain("<table");
  });

  it("exports to a file named after the campaign", () => {
    expect(imcFileName("Ra mắt thẻ Đi Xa 2026", "md")).toBe("imc-plan-ra-mat-the-di-xa-2026.md");
    expect(imcFileName("", "json")).toBe("imc-plan.json");
  });
});

describe("the crew runs the IMC plan", () => {
  it("dispatches each task through DLP with its answer format, and saves the plan as the answers come in", async () => {
    const hub = fakeHub();
    const mem = memStore(initialCrewState({ id: "c-imc", title: "Spring", sop: "imc-plan" }, crew), initialCrewInternal());
    const saved: ImcPlan[] = [];
    const spent: number[] = [];
    const budget: CrewBudget = { check: async () => ({ ok: true }), record: async (r) => void spent.push(r.costUsd) };
    let n = 0;
    const runtime = new CrewRuntime({
      store: mem.store,
      hub: hub.call,
      project: "lumen-studio",
      crew,
      // The AI cost cap of the crew, in USD: the media budget of the plan (billions of VND) never counts against it.
      capUsd: 10,
      budget,
      facts: {
        angleTotal: async () => null,
        brief: async () => "Context: launch a card. Media budget 5 billion VND. Card 4111 1111 1111 1111 in the notes.",
        brain: async () => ({ banned: [], standards: [] }),
        gates: async () => GATES.map((g) => ({ key: g.key, label: g.label, passed: true, detail: "ok" })),
      },
      onTaskDone: async (state, key) => {
        if (!(IMC_TASKS as readonly string[]).includes(key)) return;
        saved.push(assembleImcPlan(Object.fromEntries(IMC_TASKS.map((k) => [k, state.tasks[k]?.status === "done" ? state.tasks[k]!.output : null]))));
      },
      now: () => 1_700_000_000_000,
      newRunId: () => `run-${++n}`,
    });
    await runtime.start({ by: "linh" });
    for (let i = 0; i < 12 && hub.running(); i++) {
      hub.finishAll();
      await runtime.sync();
    }
    const state = mem.state();
    expect(Object.values(state.tasks).every((t) => t.status === "done")).toBe(true);

    // Every task run went out after a DLP inspection of its prompt, masked, with the format the app reads back.
    const sent = hub.calls.filter((c) => c.method === "POST" && c.path.endsWith("/task-runs"));
    const inspected = hub.calls.filter((c) => c.method === "POST" && c.path.endsWith("/dlp/inspect"));
    expect(sent).toHaveLength(8);
    expect(inspected.length).toBeGreaterThanOrEqual(8);
    for (const c of sent) expect(String(c.body!.task)).not.toContain("4111 1111 1111 1111");
    const research = sent.find((c) => (c.body!.input as { task: string }).task === "research-market")!;
    expect(research.body!.profile).toBe("lumen-lead");
    expect(String(research.body!.task)).toMatch(/## How to answer\n.*"publisher"/s);

    // The plan is saved after each of its tasks, and the last one is the whole plan.
    expect(saved.length).toBe(IMC_TASKS.length);
    expect(saved.at(-1)).toEqual(fullPlan());

    // The crew's spend is its hub runs' USD, apart from the media budget of the plan.
    expect(state.crew.spentUsd).toBeCloseTo(8 * 0.25, 5);
    expect(state.crew.stopReason ?? null).toBeNull();
    expect(Math.max(...spent)).toBeLessThanOrEqual(0.25);
  });
});

// The plan in the Research step, on a real PostgreSQL when TEST_DATABASE_URL names a server: next to the team's notes.

const admin = process.env.TEST_DATABASE_URL;
const scratch = `cw_test_${randomUUID().replace(/-/g, "").slice(0, 12)}`;

describe.skipIf(!admin)("the IMC plan on PostgreSQL", () => {
  let adminPool: Pool;
  let pool: Pool;
  let campaignId = "";

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    pool = new Pool({ connectionString: url.toString(), max: 2 });
    pool.on("error", () => undefined);
    await migrate(drizzle(pool), { migrationsFolder: "drizzle" });
    const db = drizzle(pool, { schema });
    const [s] = await db.insert(schema.spaces).values({ slug: "northwind-retail", name: "Northwind Retail", hubProject: "lumen-retail" }).returning();
    const [m] = await db.insert(schema.members).values({ hubLogin: "linh.tran", displayName: "Linh Tran", workspaceRole: "author" }).returning();
    const [c] = await db.insert(schema.campaigns).values({ spaceId: s!.id, title: "Spring card launch", sop: "imc-plan", createdBy: m!.id }).returning();
    campaignId = c!.id;
  }, 60_000);

  afterAll(async () => {
    await pool?.end();
    await adminPool?.query(`DROP DATABASE IF EXISTS ${scratch} WITH (FORCE)`);
    await adminPool?.end();
  });

  it("saves the plan into the Research step's payload and keeps the team's notes", async () => {
    const db = drizzle(pool, { schema }) as unknown as Db;
    const read = async () => (await db.select({ payload: schema.creativeSteps.payload }).from(schema.creativeSteps).where(eq(schema.creativeSteps.campaignId, campaignId)))[0]!.payload;
    await saveImcPlan(db, campaignId, assembleImcPlan({ "research-market": ANSWERS["research-market"]! }));
    expect(imcPlanOf(await read())!.from).toEqual(["research-market"]);
    await saveStep(db, campaignId, "research", { ...(await read()), notes: "Our own **notes**" }, null);
    await saveImcPlan(db, campaignId, fullPlan());
    const payload = await read();
    expect(payload.notes).toBe("Our own **notes**");
    expect(imcPlanOf(payload)).toEqual(fullPlan());
  });
});
