import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import * as schema from "@/db/schema";
import { assetUse, type Rights } from "@/lib/assets/rights";
import { blankGovernance, type Governance } from "@/lib/connectors/governance";
import { connectorById, defaultRoute } from "@/lib/connectors/registry";
import { governedCall, type CallInput, type CallRecord, type ConnectorStore, type ServiceDeps } from "@/lib/connectors/service";
import type { Inspection } from "@/lib/dlp";
import { planImport, type SourceItem } from "@/lib/drive/model";
import {
  APPROVER,
  canApprove,
  daysLeft,
  exclusionOf,
  knowledgeForPrompt,
  NOTICE_DAYS,
  noticesOf,
  parseWindow,
  readableByAgents,
  shownStatus,
  transition,
  type PromptItem,
} from "@/lib/knowledge/lifecycle";

// The lifecycle of a space's knowledge: a status and a window on every layer, document, Drive file and P.O.P template;
// an edit is a draft the Creative Director approves; the agents read only what is approved and inside its window; the
// inbox warns 30 days ahead; usage rights refuse a call outside their channel or region. The pure parts run everywhere;
// the store runs on a real PostgreSQL when TEST_DATABASE_URL names a server this test may create a scratch database on.

const NOW = new Date("2026-12-01T12:00:00Z");
const day = (d: number) => new Date(NOW.getTime() + d * 86_400_000);

describe("status and window", () => {
  it("gives the agents only what is approved, inside its window, still at its source", () => {
    const ok = { status: "approved" as const, validFrom: null, validUntil: null };
    expect(exclusionOf(ok, NOW)).toBeNull();
    expect(readableByAgents(ok, NOW)).toBe(true);
    expect(exclusionOf({ ...ok, status: "draft" }, NOW)).toBe("draft");
    expect(exclusionOf({ ...ok, status: "in_review" }, NOW)).toBe("in_review");
    expect(exclusionOf({ ...ok, status: "expired" }, NOW)).toBe("expired");
    expect(exclusionOf({ ...ok, validFrom: day(2) }, NOW)).toBe("not_yet");
    expect(exclusionOf({ ...ok, validUntil: day(-1) }, NOW)).toBe("expired");
    expect(exclusionOf({ ...ok, validFrom: day(-5), validUntil: day(5) }, NOW)).toBeNull();
    expect(exclusionOf({ ...ok, removedAt: day(-1) }, NOW)).toBe("removed");
    // An approved item past its window reads expired to a person too.
    expect(shownStatus({ ...ok, validUntil: day(-1) }, NOW)).toBe("expired");
    expect(shownStatus({ ...ok, validFrom: day(3) }, NOW)).toBe("approved");
  });

  it("makes the Creative Director the approver: a member submits, only the approver approves, sends back or retires", () => {
    expect(APPROVER).toBe("creative_director");
    expect(canApprove("creative_director")).toBe(true);
    expect(canApprove("cmo")).toBe(true);
    expect(canApprove("team_lead")).toBe(false);
    expect(transition("draft", "submit", "member")).toEqual({ ok: true, status: "in_review" });
    expect(transition("approved", "submit", "member")).toMatchObject({ ok: false });
    expect(transition("in_review", "approve", "team_lead")).toMatchObject({ ok: false, error: /Creative Director/ });
    expect(transition("in_review", "approve", "creative_director")).toEqual({ ok: true, status: "approved" });
    expect(transition("draft", "approve", "cmo")).toEqual({ ok: true, status: "approved" });
    expect(transition("in_review", "reject", "creative_director")).toEqual({ ok: true, status: "draft" });
    expect(transition("draft", "reject", "creative_director")).toMatchObject({ ok: false });
    expect(transition("approved", "expire", "creative_director")).toEqual({ ok: true, status: "expired" });
    expect(transition("approved", "expire", "member")).toMatchObject({ ok: false });
  });

  it("reads a window as whole days, UTC, and refuses one that ends before it starts", () => {
    expect(parseWindow({ validFrom: "2026-12-01", validUntil: "2026-12-31" })).toEqual({
      ok: true,
      validFrom: new Date("2026-12-01T00:00:00.000Z"),
      validUntil: new Date("2026-12-31T23:59:59.999Z"),
    });
    expect(parseWindow({ validFrom: "", validUntil: null })).toEqual({ ok: true, validFrom: null, validUntil: null });
    expect(parseWindow({ validFrom: "01/12/2026" })).toMatchObject({ ok: false });
    expect(parseWindow({ validFrom: "2026-12-31", validUntil: "2026-12-01" })).toMatchObject({ ok: false, error: /ends before/ });
  });
});

const item = (over: Partial<PromptItem>): PromptItem => ({ kind: "doc", id: "x", title: "X", text: "text", status: "approved", validFrom: null, validUntil: null, ...over });

describe("the knowledge the prompt carries", () => {
  it("leaves out drafts, items in review, expired, not yet valid and removed items, and names why", () => {
    const out = knowledgeForPrompt(
      [
        item({ kind: "pop", id: "p", title: "KV prompt", text: "Use warm light." }),
        item({ kind: "layer", id: "l", title: "Layer 1: Identity", text: "We are bright." }),
        item({ kind: "doc", id: "d1", title: "Old tone", text: "OLD", validUntil: day(-1) }),
        item({ kind: "doc", id: "d2", title: "Tết guide", text: "LATER", validFrom: day(10) }),
        item({ kind: "drive", id: "f1", title: "deleted.pdf", text: "GONE", removedAt: day(-2) }),
        item({ kind: "drive", id: "f2", title: "pending.pdf", text: "PENDING", status: "in_review" }),
        item({ kind: "doc", id: "d3", title: "New claims", text: "DRAFT", status: "draft" }),
      ],
      NOW,
    );
    expect(out.included.map((i) => i.id)).toEqual(["l", "p"]);
    expect(out.text).toBe("### Layer 1: Identity\nWe are bright.\n\n### KV prompt\nUse warm light.");
    for (const word of ["OLD", "LATER", "GONE", "PENDING", "DRAFT"]) expect(out.text).not.toContain(word);
    expect(Object.fromEntries(out.excluded.map((e) => [e.id, e.why]))).toEqual({ d1: "expired", d2: "not_yet", f1: "removed", f2: "in_review", d3: "draft" });
  });

  it("warns 30 days ahead of a window or of usage rights that run out", () => {
    expect(NOTICE_DAYS).toBe(30);
    expect(daysLeft(day(30), NOW)).toBe(30);
    expect(daysLeft(day(31), NOW)).toBeNull();
    expect(daysLeft(day(-1), NOW)).toBeNull();
    const notices = noticesOf(
      [
        { kind: "doc", id: "a", title: "Tone guide", space: "lumen", until: day(20), live: true },
        { kind: "rights", id: "b", title: "model.jpg", space: "lumen", until: day(3), live: true },
        { kind: "drive", id: "c", title: "far.pdf", space: "lumen", until: day(60), live: true },
        { kind: "pop", id: "d", title: "retired", space: "lumen", until: day(5), live: false },
      ],
      NOW,
    );
    expect(notices).toEqual([
      { kind: "rights", id: "b", title: "model.jpg", space: "lumen", until: "2026-12-04", days: 3 },
      { kind: "doc", id: "a", title: "Tone guide", space: "lumen", until: "2026-12-21", days: 20 },
    ]);
  });
});

describe("usage rights by channel, region and the space's policy", () => {
  const licensed: Rights = { licence: "Stock A", expiresAt: day(100), channels: ["social", "ooh"], regions: ["vn"] };
  const none: Rights = { licence: null, expiresAt: null, channels: [], regions: [] };

  it("refuses a channel or a region the licence does not cover", () => {
    expect(assetUse("kv.jpg", licensed, { channel: "social", region: "vn" }, NOW)).toMatchObject({ ok: true });
    expect(assetUse("kv.jpg", licensed, { channel: "tvc" }, NOW)).toMatchObject({ ok: false, code: "channel_not_allowed" });
    expect(assetUse("kv.jpg", licensed, { region: "th" }, NOW)).toMatchObject({ ok: false, code: "region_not_allowed" });
    expect(assetUse("kv.jpg", { ...licensed, regions: ["worldwide"] }, { region: "th" }, NOW)).toMatchObject({ ok: true });
    expect(assetUse("kv.jpg", { ...licensed, expiresAt: day(-1) }, {}, NOW)).toMatchObject({ ok: false, code: "rights_expired" });
  });

  it("warns on an unlicensed asset by default and refuses it where the space blocks", () => {
    expect(assetUse("draft.png", none, {}, NOW)).toEqual({ ok: true, warning: expect.stringContaining("no usage rights") });
    expect(assetUse("draft.png", none, { unlicensed: "warn" }, NOW)).toMatchObject({ ok: true });
    expect(assetUse("draft.png", none, { unlicensed: "block" }, NOW)).toMatchObject({ ok: false, code: "rights_missing" });
  });
});

// The connector seam refuses a call whose input asset is not allowed where the call goes.

const approval = { by: "reviewer", at: "2026-10-01T00:00:00Z" };
const approved = (id: string): Governance => ({ ...blankGovernance(id), itApproval: approval, legalApproval: approval, regionApproval: connectorById(id)?.regionGate ? approval : null });
const KV = "6f1c2a7e-0b0c-4c8e-9d61-2f3b4c5d6e7f";

function callDeps() {
  const calls: CallRecord[] = [];
  const asked: { ids: string[]; use: unknown }[] = [];
  let inspected = 0;
  const store: ConnectorStore = {
    governance: async (c) => (c === "firefly" ? approved(c) : blankGovernance(c)),
    hasKey: async (c) => c === "firefly",
    credentials: async (c) => (c === "firefly" ? { apiKey: "fake-key-firefly" } : null),
    spaceEnabled: async () => true,
    route: async (slot) => defaultRoute(slot),
    connectorSpent: async () => 0,
    slotSpent: async () => 0,
    record: async (call) => {
      calls.push(call);
      return `call-${calls.length}`;
    },
    enqueue: async () => ({ jobId: "job-1", webhookUrl: null }),
    started: async () => {},
    settle: async () => true,
  };
  const deps: ServiceDeps = {
    store,
    hub: async (_path: string, init: RequestInit) => {
      inspected += 1;
      const text = (JSON.parse(String(init.body)) as { text: string }).text;
      return Response.json({ mode: "redact", blocked: false, text, findings: [] } satisfies Inspection);
    },
    http: (async () => {
      throw new Error("no network in tests");
    }) as typeof fetch,
    adapters: {},
    ingest: async () => [],
    emit: async () => {},
    unusableAssets: async (_space, ids, use) => {
      asked.push({ ids, use });
      const r: Rights = { licence: "Stock A", expiresAt: null, channels: ["social"], regions: ["vn"] };
      return ids.flatMap((id) => {
        const v = assetUse("kv.jpg", r, use ?? {}, NOW);
        return v.ok ? [] : [{ id, name: "kv.jpg", reason: v.reason, code: v.code }];
      });
    },
    now: () => NOW,
  };
  return { deps, calls, asked, inspected: () => inspected };
}

const call = (extra: Partial<CallInput> = {}): CallInput => ({
  slot: "visual.key_visual",
  spaceId: "0e2b9f1c-1111-4c8e-9d61-2f3b4c5d6e7f",
  hubProject: "lumen-demo",
  prompt: "a lantern festival key visual",
  level: "internal",
  login: "designer",
  memberId: "member-1",
  inputAssetIds: [KV],
  ...extra,
});

describe("governedCall and the target channel and region", () => {
  it("refuses an input asset not licensed for the call's channel, before the DLP inspection", async () => {
    const t = callDeps();
    const r = await governedCall(t.deps, call({ channel: "tvc", region: "vn" }));
    expect(r).toMatchObject({ status: "refused", message: "the usage rights of kv.jpg do not cover the tvc channel" });
    expect(t.asked).toEqual([{ ids: [KV], use: { channel: "tvc", region: "vn" } }]);
    expect(t.inspected()).toBe(0);
    expect(t.calls).toMatchObject([{ status: "refused", reason: "rights_not_allowed", costUsd: 0 }]);
  });

  it("refuses one not licensed for the call's region", async () => {
    const t = callDeps();
    const r = await governedCall(t.deps, call({ region: "th" }));
    expect(r).toMatchObject({ status: "refused" });
    expect(t.calls).toMatchObject([{ reason: "rights_not_allowed" }]);
  });

  it("lets a call that names no channel or region past the rights check", async () => {
    const t = callDeps();
    // No adapter is wired here: what follows the inspection does not matter to this test.
    await governedCall(t.deps, call()).catch(() => null);
    expect(t.asked).toEqual([{ ids: [KV], use: undefined }]);
    expect(t.calls.find((c) => c.reason === "rights_not_allowed")).toBeUndefined();
    expect(t.inspected()).toBe(1);
  });
});

describe("a file deleted at its source", () => {
  const file = (id: string): SourceItem => ({ id, path: `/${id}.pdf`, name: `${id}.pdf`, size: 10, tag: "t1", contentType: "application/pdf" });
  const known = [
    { externalId: "a", externalTag: "t1" },
    { externalId: "b", externalTag: "t1" },
  ];

  it("is marked removed when the listing held every file of the source", () => {
    expect(planImport([file("a")], known, 100, true).removed).toEqual(["b"]);
  });

  it("is not, when the listing was cut at its limit", () => {
    expect(planImport([file("a")], known, 100, false).removed).toEqual([]);
    expect(planImport([file("a")], known).removed).toEqual([]);
  });
});

describe("the migration", () => {
  const sql = readFileSync(new URL("../drizzle/0017_knowledge_lifecycle.sql", import.meta.url), "utf8");

  it("keeps existing knowledge approved and asset rights untouched", () => {
    for (const table of ["knowledge_layers", "pop_prompts", "drive_files"]) {
      expect(sql).toContain(`ALTER TABLE "${table}" ADD COLUMN "status" text DEFAULT 'approved' NOT NULL`);
    }
    expect(sql).toContain(`UPDATE "drive_files" SET "approved_version" = "current_version"`);
    expect(sql).toContain(`ALTER TABLE "spaces" ADD COLUMN "unlicensed_policy" text DEFAULT 'warn' NOT NULL`);
    // No statement rewrites or drops a rights column of the assets.
    expect(sql).not.toMatch(/(licence|rights_expires_at|channels|regions)"?\s*(SET|DROP)/i);
    expect(sql).not.toMatch(/UPDATE "assets"/);
  });
});

// The store, on PostgreSQL.

const admin = process.env.TEST_DATABASE_URL;
const scratch = `cw_test_${randomUUID().replace(/-/g, "").slice(0, 12)}`;

describe.skipIf(!admin)("the knowledge store on PostgreSQL", () => {
  let adminPool: Pool;
  let pool: Pool;
  const db = () => drizzle(pool, { schema });
  const ids: Record<string, string> = {};
  const space = () => ({ id: ids.space!, name: "Lumen Studio" });

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    pool = new Pool({ connectionString: url.toString(), max: 4 });
    await migrate(drizzle(pool), { migrationsFolder: "drizzle" });
    for (const login of ["lead", "cd"]) {
      const [m] = await db().insert(schema.members).values({ hubLogin: login, displayName: login }).returning({ id: schema.members.id });
      ids[login] = m!.id;
    }
    const [s] = await db().insert(schema.spaces).values({ slug: "lumen-studio", name: "Lumen Studio" }).returning({ id: schema.spaces.id });
    ids.space = s!.id;
    await db()
      .insert(schema.knowledgeLayers)
      .values([1, 2, 3, 4, 5].map((layer) => ({ spaceId: s!.id, layer, title: `Layer ${layer}`, body: `body ${layer}` })));
  }, 60_000);

  afterAll(async () => {
    await pool?.end();
    await adminPool?.query(`DROP DATABASE IF EXISTS ${scratch} WITH (FORCE)`);
    await adminPool?.end();
  });

  it("starts a space with the warn policy and its brain approved", async () => {
    const [row] = await db().select({ p: schema.spaces.unlicensedPolicy }).from(schema.spaces).where(eq(schema.spaces.id, ids.space!));
    expect(row!.p).toBe("warn");
    const layers = await db().select({ status: schema.knowledgeLayers.status }).from(schema.knowledgeLayers).where(eq(schema.knowledgeLayers.spaceId, ids.space!));
    expect(layers.map((l) => l.status)).toEqual(["approved", "approved", "approved", "approved", "approved"]);
  });

  it("keeps an edit of the brain as a draft until the Creative Director approves it", async () => {
    const { loadBrain } = await import("@/lib/brain/store");
    const { brainHash } = await import("@/lib/brain/document");
    const { brainDraftOf, promptKnowledgeOf, reviewBrain, saveBrainDraft } = await import("@/lib/knowledge/store");
    const live = await loadBrain(db(), space());
    const edited = { ...live, layers: live.layers.map((l) => (l.layer === 1 ? { ...l, body: "edited by the lead" } : l)) };
    await saveBrainDraft(db(), space(), edited, brainHash(live), { memberId: ids.lead! });
    expect((await brainDraftOf(db(), ids.space!))!.status).toBe("draft");
    expect((await loadBrain(db(), space())).layers[0]!.body).toBe("body 1");
    expect((await promptKnowledgeOf(db(), ids.space!)).text).not.toContain("edited by the lead");

    const lead = { memberId: ids.lead!, login: "lead", name: "lead", role: "team_lead" as const };
    const cd = { memberId: ids.cd!, login: "cd", name: "cd", role: "creative_director" as const };
    expect(await reviewBrain(db(), space(), "submit", lead)).toMatchObject({ ok: true, status: "in_review" });
    expect(await reviewBrain(db(), space(), "approve", lead)).toMatchObject({ ok: false, status: 403 });
    expect(await reviewBrain(db(), space(), "approve", cd)).toMatchObject({ ok: true, status: "approved" });
    expect(await brainDraftOf(db(), ids.space!)).toBeNull();
    expect((await loadBrain(db(), space())).layers[0]!.body).toBe("edited by the lead");
    expect((await promptKnowledgeOf(db(), ids.space!)).text).toContain("edited by the lead");
  });

  it("leaves an expired layer out of the prompt and warns of one that runs out soon", async () => {
    const { noticesFor, promptKnowledgeOf } = await import("@/lib/knowledge/store");
    const { and } = await import("drizzle-orm");
    const at = (layer: number) => and(eq(schema.knowledgeLayers.spaceId, ids.space!), eq(schema.knowledgeLayers.layer, layer));
    await db().update(schema.knowledgeLayers).set({ validUntil: new Date(Date.now() - 1000) }).where(at(4));
    await db().update(schema.knowledgeLayers).set({ validUntil: new Date(Date.now() + 10 * 86_400_000) }).where(at(5));
    const prompt = await promptKnowledgeOf(db(), ids.space!);
    expect(prompt.text).not.toContain("body 4");
    expect(prompt.text).toContain("body 5");
    expect(prompt.excluded).toContainEqual(expect.objectContaining({ kind: "layer", why: "expired" }));
    const notices = await noticesFor(db(), [ids.space!]);
    expect(notices).toContainEqual(expect.objectContaining({ kind: "layer", space: "lumen-studio", days: 10 }));
  });
});
