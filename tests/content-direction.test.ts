import { randomUUID } from "node:crypto";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import type { Db } from "@/db/client";
import * as schema from "@/db/schema";
import { eventsOf, type ThreadRecord, type ThreadStore } from "@/lib/agui/store";
import {
  KEY_MESSAGE_DOC,
  alignChannels,
  briefDoc,
  briefGaps,
  channelsMissing,
  designBriefFromAnswer,
  designBriefMarkdown,
  designBriefInstructions,
  docRefOf,
  isDirectionTask,
  isDocFormat,
  keyMessageFromAnswer,
  keyMessageInstructions,
  keyMessageMarkdown,
  parseDesignBrief,
  parseKeyMessage,
  planChannels,
} from "@/lib/create/direction";
import { designBriefText, directionText, headDoc, saveCrewDesignBrief, saveCrewKeyMessage, saveDoc } from "@/lib/create/direction-store";
import { saveImcPlan, saveStep, loadCampaign } from "@/lib/create/store";
import { assembleImcPlan } from "@/lib/create/imc";
import { briefOf, directionHook } from "@/lib/crew/campaign";
import { planCampaign, validatePlan } from "@/lib/crew/plan";
import { crewOf } from "@/lib/crew/profiles";
import { CrewRuntime, initialCrewInternal, initialCrewState, type CrewInternal, type CrewState } from "@/lib/crew/runtime";
import { headsOf } from "@/lib/review/store";
import { GATES } from "@/lib/review/gates";

// The Translate step's documents: the key message (main, by audience, by channel) and one design brief for each visual
// format. They are versions of the campaign with review pins, the Visual task reads its format's design brief before it
// builds the image prompt, and a campaign with an IMC plan writes its key message per channel of that plan.

const KEY_MESSAGE_ANSWER = [
  "Here is the key message.",
  "```json",
  JSON.stringify({
    main: "Travel more, pay less on fees.",
    audiences: [
      { audience: "Young professionals", message: "Your card works the way you travel." },
      { audience: "Students", message: "" },
    ],
    channels: [
      { channel: "social", message: "Fees gone, in one tap." },
      { channel: "Radio", message: "A channel the plan does not have." },
    ],
  }),
  "```",
].join("\n");

const BRIEF_ANSWER = [
  "```json",
  JSON.stringify({
    goal: "Make the no-fee travel card the first thing a young professional sees.",
    keyMessage: "Travel more, pay less on fees.",
    mandatory: ["Logo bottom right", "- Card shown at 45 degrees"],
    layout: "Hero image left, headline right, card bottom.",
    colors: "Brand teal on warm white.",
    typography: "Headline in the brand serif, 64 pt.",
    dos: ["Keep 15% safe margin"],
    donts: "No stock airport photos\nNo price claims",
    legal: "Terms apply. Issued by the bank.",
  }),
  "```",
].join("\n");

const IMC_ANSWERS: Record<string, string> = {
  channels: '```json\n{"channels": [{"name": "Social", "role": "Reach", "phase": "Launch"}, {"name": "Search", "role": "Intent", "phase": "Sustain"}]}\n```',
};

describe("reading the crew's answers", () => {
  it("reads the key message and keeps the audiences and channels it names", () => {
    const km = keyMessageFromAnswer(KEY_MESSAGE_ANSWER)!;
    expect(km.main).toBe("Travel more, pay less on fees.");
    expect(km.audiences).toEqual([
      { audience: "Young professionals", message: "Your card works the way you travel." },
      { audience: "Students", message: "" },
    ]);
    expect(km.channels.map((c) => c.channel)).toEqual(["social", "Radio"]);
    expect(keyMessageFromAnswer("no json here")).toBeNull();
    expect(keyMessageFromAnswer('```json\n{"audiences": []}\n```')).toBeNull();
  });

  it("reads a design brief with all its sections, for the format of the task", () => {
    const b = designBriefFromAnswer(BRIEF_ANSWER, "kv")!;
    expect(b.format).toBe("kv");
    expect(b.mandatory).toEqual(["Logo bottom right", "Card shown at 45 degrees"]);
    expect(b.donts).toEqual(["No stock airport photos", "No price claims"]);
    expect(b.legal).toBe("Terms apply. Issued by the bank.");
    expect(briefGaps(b)).toEqual([]);
    expect(designBriefFromAnswer('```json\n{"colors": "red"}\n```', "kv")).toBeNull();
    expect(briefGaps({ ...b, colors: "", dos: [] })).toEqual(["Colors", "Do"]);
  });

  it("asks for the answer shape, and for the plan's channels only when it has them", () => {
    expect(keyMessageInstructions()).toMatch(/```json/);
    expect(keyMessageInstructions()).not.toMatch(/IMC plan/);
    expect(keyMessageInstructions(["Social", "Search"])).toMatch(/channels are the ones of the IMC plan, no others: Social, Search/);
    expect(designBriefInstructions("kv")).toMatch(/KV 16:9.*"goal".*"legal"/s);
  });
});

describe("the documents as Markdown", () => {
  it("round-trips the key message and the design brief through the text a person edits", () => {
    const km = keyMessageFromAnswer(KEY_MESSAGE_ANSWER)!;
    const md = keyMessageMarkdown(km);
    expect(md).toMatch(/^# Key message\n\n## Main message\nTravel more/);
    expect(parseKeyMessage(md)).toEqual(km);
    expect(keyMessageMarkdown(parseKeyMessage(md)!)).toBe(md);
    const b = designBriefFromAnswer(BRIEF_ANSWER, "social")!;
    const bmd = designBriefMarkdown(b);
    expect(bmd).toMatch(/^# Design brief: Social 4:5/);
    expect(parseDesignBrief(bmd, "social")).toEqual(b);
    // A person's edit of one section changes that section only.
    const edited = bmd.replace("Hero image left, headline right, card bottom.", "Headline top, card centre.");
    expect(parseDesignBrief(edited, "social")).toEqual({ ...b, layout: "Headline top, card centre." });
  });

  it("reads an empty template as no document", () => {
    expect(parseKeyMessage(keyMessageMarkdown({ main: "", audiences: [], channels: [] }))).toBeNull();
    expect(parseDesignBrief(designBriefMarkdown({ format: "kv", goal: "", keyMessage: "", mandatory: [], layout: "", colors: "", typography: "", dos: [], donts: [], legal: "" }), "kv")).toBeNull();
  });

  it("tells a document's version format from a deliverable's", () => {
    expect(isDocFormat(KEY_MESSAGE_DOC)).toBe(true);
    expect(isDocFormat(briefDoc("kv"))).toBe(true);
    expect(isDocFormat("kv")).toBe(false);
    expect(docRefOf(briefDoc("storyboard"))).toEqual({ kind: "brief", format: "storyboard" });
    expect(docRefOf("doc:brief:pr")).toEqual({ kind: "brief", format: "pr" });
    expect(docRefOf("doc:brief:nope")).toBeNull();
    expect(isDirectionTask("key-message") && isDirectionTask("design-brief-kv") && !isDirectionTask("visual-kv")).toBe(true);
  });
});

describe("the key message per channel of the IMC plan", () => {
  const plan = assembleImcPlan(IMC_ANSWERS);
  it("uses the plan's channels, in its order, keeps what was written for them and drops the others", () => {
    expect(planChannels(plan)).toEqual(["Social", "Search"]);
    const km = alignChannels(keyMessageFromAnswer(KEY_MESSAGE_ANSWER)!, planChannels(plan));
    expect(km.channels).toEqual([
      { channel: "Social", message: "Fees gone, in one tap." },
      { channel: "Search", message: "" },
    ]);
    expect(channelsMissing(km, planChannels(plan))).toEqual(["Search"]);
  });
  it("leaves the channels as written when the campaign has no plan", () => {
    const km = keyMessageFromAnswer(KEY_MESSAGE_ANSWER)!;
    expect(alignChannels(km, [])).toBe(km);
    expect(planChannels(null)).toEqual([]);
  });
});

describe("the crew's plan writes the documents before the work that reads them", () => {
  it("plans the key message, then a design brief for each visual format, then the visual that reads it", () => {
    const plan = planCampaign("integrated-campaign");
    expect(validatePlan(plan)).toBeNull();
    const by = (k: string) => plan.find((t) => t.key === k)!;
    expect(plan.map((t) => t.key)).toEqual([
      "brief", "brand-review", "compliance-review", "key-message", "copy", "design-brief-kv", "design-brief-social", "design-brief-storyboard",
      "visual-kv", "visual-social", "visual-storyboard", "compliance-final", "produce",
    ]);
    expect(by("key-message")).toMatchObject({ role: "copywriter", needsAngle: true });
    expect(by("key-message").instructions).toMatch(/```json/);
    expect(by("copy").dependsOn).toContain("key-message");
    for (const f of ["kv", "social", "storyboard"]) {
      expect(by(`design-brief-${f}`).dependsOn).toContain("key-message");
      expect(by(`design-brief-${f}`).instructions).toMatch(/"legal"/);
      expect(by(`visual-${f}`).dependsOn).toContain(`design-brief-${f}`);
    }
  });
  it("plans no design brief for a SOP with no visual format, and leaves the IMC plan's tasks alone", () => {
    expect(planCampaign("article-pr").map((t) => t.key)).toEqual(["brief", "brand-review", "compliance-review", "key-message", "copy", "compliance-final", "produce"]);
    expect(planCampaign("imc-plan").some((t) => isDirectionTask(t.key))).toBe(false);
  });
});

// ---- the Visual task's prompt -------------------------------------------------------------------------------------

function memStore(state: CrewState, internal: CrewInternal) {
  let rec: ThreadRecord<CrewState, CrewInternal> = { id: "thread-dir", seq: 0, state, internal };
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

function fakeHub() {
  const calls: { path: string; body: Record<string, unknown> }[] = [];
  const runs = new Map<number, { task: string; state: string; output: string | null }>();
  let next = 1;
  const p = "/v1/projects/lumen-studio";
  const call = async (path: string, init: RequestInit): Promise<Response> => {
    const method = init.method ?? "GET";
    const body = typeof init.body === "string" && init.body ? (JSON.parse(init.body) as Record<string, unknown>) : {};
    if (method === "POST") calls.push({ path, body });
    if (method === "POST" && path === `${p}/dlp/inspect`) return Response.json({ mode: "redact", blocked: false, text: String(body.text), findings: [] });
    if (method === "POST" && path === `${p}/task-runs`) {
      const id = next++;
      runs.set(id, { task: String((body.input as { task: string }).task), state: "running", output: null });
      return Response.json({ task_id: 900 + id, run_id: id, attempt: 1, state: "queued" });
    }
    let m = path.match(/\/task-runs\/(\d+)$/);
    if (m) {
      const id = Number(m[1]) - 900;
      const r = runs.get(id)!;
      return Response.json({ task_id: 900 + id, run_id: id, state: r.state, output: r.output });
    }
    m = path.match(/\/runs\/(\d+)\/events\?after=(\d+)$/);
    if (m) return Response.json({ state: runs.get(Number(m[1]))!.state, events: [], more: false });
    m = path.match(/\/runs\/(\d+)\/tool-stats$/);
    if (m) return Response.json({ tools: [] });
    m = path.match(/\/runs\/(\d+)$/);
    if (m) {
      const r = runs.get(Number(m[1]))!;
      return Response.json({ id: Number(m[1]), state: r.state, spend: { cost_usd: 0.1 }, started_at: "2026-11-20T10:00:00Z", finished_at: r.state === "running" ? null : "2026-11-20T10:01:00Z" });
    }
    return Response.json({ error: "no route" }, { status: 404 });
  };
  const finishAll = () => {
    for (const r of runs.values()) if (r.state === "running") Object.assign(r, { state: "done", output: r.task === "key-message" ? KEY_MESSAGE_ANSWER : r.task.startsWith("design-brief-") ? BRIEF_ANSWER : `answer of ${r.task}` });
  };
  return { call, calls, finishAll, running: () => [...runs.values()].some((r) => r.state === "running") };
}

describe("the Visual task reads the design brief first", () => {
  it("puts the design brief of its format in its prompt, and nothing of another format", async () => {
    const hub = fakeHub();
    const crew = crewOf({ slug: "lumen", name: "Lumen" });
    const mem = memStore(initialCrewState({ id: "c-dir", title: "Spring", sop: "key-visual" }, crew), initialCrewInternal());
    let n = 0;
    const runtime = new CrewRuntime({
      store: mem.store,
      hub: hub.call,
      project: "lumen-studio",
      crew,
      facts: {
        angleTotal: async () => 30,
        brief: async () => "Context: launch a travel card.",
        brain: async () => ({ banned: [], standards: [] }),
        // The live version of the brief of each format: what a person last saved, not what the crew first wrote.
        designBrief: async (f) => (f === "kv" ? "# Design brief: KV 16:9\n\n## Layout\nA person moved the headline to the top." : null),
        gates: async () => GATES.map((g) => ({ key: g.key, label: g.label, passed: true, detail: "ok" })),
      },
      now: () => 1_700_000_000_000,
      newRunId: () => `run-${++n}`,
    });
    await runtime.start({ by: "linh" });
    for (let i = 0; i < 20 && hub.running(); i++) {
      hub.finishAll();
      await runtime.sync();
    }
    const sent = (task: string) => hub.calls.find((c) => c.path.endsWith("/task-runs") && (c.body.input as { task: string }).task === task)!.body.task as string;
    const kv = sent("visual-kv");
    expect(kv).toMatch(/## Design brief of the kv \(read it before you build the image prompt\)\n# Design brief: KV 16:9/);
    expect(kv).toContain("A person moved the headline to the top.");
    expect(kv.indexOf("## Design brief of the kv")).toBeLessThan(kv.indexOf("## Brief\n"));
    // The social visual has no live brief here: its prompt has what the dependency wrote, as earlier work, no design-brief section.
    expect(sent("visual-social")).not.toContain("## Design brief of the");
    expect(sent("visual-social")).toContain("Write the design brief of the Social 4:5");
    // The key message task asks for its answer shape.
    expect(sent("key-message")).toMatch(/## How to answer\nWrite the key message/);
  });
});

// ---- the documents on PostgreSQL (TEST_DATABASE_URL names a server) -----------------------------------------------

const admin = process.env.TEST_DATABASE_URL;
const scratch = `cw_test_${randomUUID().replace(/-/g, "").slice(0, 12)}`;

describe.skipIf(!admin)("the documents as versions on PostgreSQL", () => {
  let adminPool: Pool;
  let pool: Pool;
  let db: Db;
  let campaignId = "";
  let memberId = "";
  let imcCampaignId = "";

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    pool = new Pool({ connectionString: url.toString(), max: 2 });
    pool.on("error", () => undefined);
    await migrate(drizzle(pool), { migrationsFolder: "drizzle" });
    db = drizzle(pool, { schema }) as unknown as Db;
    const [s] = await db.insert(schema.spaces).values({ slug: "northwind-retail", name: "Northwind Retail", hubProject: "lumen-retail" }).returning();
    const [m] = await db.insert(schema.members).values({ hubLogin: "linh.tran", displayName: "Linh Tran", workspaceRole: "author" }).returning();
    memberId = m!.id;
    const [c] = await db.insert(schema.campaigns).values({ spaceId: s!.id, title: "Spring card launch", sop: "key-visual", createdBy: memberId }).returning();
    campaignId = c!.id;
    const [i] = await db.insert(schema.campaigns).values({ spaceId: s!.id, title: "Spring IMC", sop: "integrated-campaign", createdBy: memberId }).returning();
    imcCampaignId = i!.id;
  }, 60_000);

  afterAll(async () => {
    await pool?.end();
    await adminPool?.query(`DROP DATABASE IF EXISTS ${scratch} WITH (FORCE)`);
    await adminPool?.end();
  });

  it("saves the crew's key message and design brief as numbered versions, and an unchanged save adds none", async () => {
    const km = await saveCrewKeyMessage(db, campaignId, memberId, keyMessageFromAnswer(KEY_MESSAGE_ANSWER)!);
    const brief = await saveCrewDesignBrief(db, campaignId, memberId, designBriefFromAnswer(BRIEF_ANSWER, "kv")!);
    expect(km).toMatchObject({ ok: true, version: 1 });
    expect(brief).toMatchObject({ ok: true, version: 2 });
    const again = await saveCrewKeyMessage(db, campaignId, memberId, keyMessageFromAnswer(KEY_MESSAGE_ANSWER)!);
    expect(again).toMatchObject({ ok: true, version: 1 });
    // A person's edit is the next version of the campaign, and it is what the Visual task reads.
    const edited = designBriefMarkdown({ ...designBriefFromAnswer(BRIEF_ANSWER, "kv")!, layout: "Headline top." });
    const v3 = await saveDoc(db, campaignId, memberId, briefDoc("kv"), edited, "edit");
    expect(v3).toMatchObject({ ok: true, version: 3 });
    expect(await designBriefText(db, campaignId, "kv")).toBe(edited);
    expect(await designBriefText(db, campaignId, "social")).toBeNull();
    expect((await headDoc(db, campaignId, briefDoc("kv")))?.version).toBe(3);
  });

  it("takes pins on a document's version as on a deliverable's, and the documents are not signed off", async () => {
    const head = (await headDoc(db, campaignId, KEY_MESSAGE_DOC))!;
    await db.insert(schema.reviewPins).values({ versionId: head.id, kind: "frame", x: 0, y: 3333, body: "[By channel] Too long for radio", createdBy: memberId });
    const pins = await db.select().from(schema.reviewPins).where(eq(schema.reviewPins.versionId, head.id));
    expect(pins.map((p) => p.body)).toEqual(["[By channel] Too long for radio"]);
    expect(await headsOf(db, campaignId)).toEqual([]);
  });

  it("writes the key message per channel of the campaign's IMC plan, and the other tasks' brief carries them", async () => {
    await saveImcPlan(db, imcCampaignId, assembleImcPlan(IMC_ANSWERS));
    await saveCrewKeyMessage(db, imcCampaignId, memberId, keyMessageFromAnswer(KEY_MESSAGE_ANSWER)!);
    const km = parseKeyMessage((await headDoc(db, imcCampaignId, KEY_MESSAGE_DOC))!.body)!;
    expect(km.channels).toEqual([
      { channel: "Social", message: "Fees gone, in one tap." },
      { channel: "Search", message: "" },
    ]);
    expect(await directionText(db, imcCampaignId)).toMatch(/^IMC plan channels: Social, Search\n\n# Key message/);
    const campaign = (await loadCampaign(db, imcCampaignId))!;
    const brief = await briefOf(db, campaign);
    expect(brief).toMatch(/### Direction\nIMC plan channels: Social, Search/);
    expect(brief).not.toContain("imcPlan");
  });

  it("saves the answers of the crew's tasks through the hook, and a task with no usable answer saves nothing", async () => {
    await saveStep(db, campaignId, "context", { goal: "x" }, null);
    const campaign = (await loadCampaign(db, campaignId))!;
    const hook = directionHook(db, campaign)!;
    const crew = crewOf({ slug: "lumen", name: "Lumen" });
    const state = initialCrewState({ id: campaignId, title: "x", sop: "key-visual" }, crew);
    state.tasks["design-brief-social"]!.status = "done";
    state.tasks["design-brief-social"]!.output = BRIEF_ANSWER;
    state.tasks["key-message"]!.status = "done";
    state.tasks["key-message"]!.output = "no json";
    await hook(state, "design-brief-social");
    await hook(state, "key-message");
    await hook(state, "visual-kv");
    expect(parseDesignBrief((await headDoc(db, campaignId, briefDoc("social")))!.body, "social")?.format).toBe("social");
    expect((await headDoc(db, campaignId, KEY_MESSAGE_DOC))!.version).toBe(1);
  });
});
