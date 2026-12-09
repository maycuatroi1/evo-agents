import { randomUUID } from "node:crypto";
import { and, eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import * as schema from "@/db/schema";
import {
  catalogCsv,
  cleanTag,
  filterCatalog,
  GENERATED_RIGHTS,
  parseBulk,
  parseRights,
  redactPrompt,
  rightsCounts,
  rightsState,
  unusableReason,
  type CatalogAsset,
  type Provenance,
} from "@/lib/assets/rights";
import type { Adapter, Step } from "@/lib/connectors/adapters";
import { blankGovernance, type Governance } from "@/lib/connectors/governance";
import { connectorById } from "@/lib/connectors/registry";
import { governedCall, type CallInput, type CallRecord, type ConnectorStore, type ServiceDeps } from "@/lib/connectors/service";
import { PASS_MARK } from "@/lib/create/flow";
import type { Inspection } from "@/lib/dlp";
import { fixtureRoute } from "./route-fixtures";

// Usage rights and provenance of a space's assets (step 9): the rights state of an asset, the refusal of an asset whose
// rights ran out in a connector call, a new version and a brand lock, the redacted prompt a generated asset keeps, the
// catalog's filters, CSV and bulk actions. The pure parts run everywhere; the store and the routes run on a real
// PostgreSQL when TEST_DATABASE_URL names a server this test may create a scratch database on.

const h = vi.hoisted(() => ({
  pool: null as unknown as import("pg").Pool | null,
  session: { org: "northwind", token: "t", login: "linh.tran", name: "Linh Tran", admin: false, expiresAt: "2099-01-01T00:00:00Z" },
  role: "member",
  space: { id: "", slug: "northwind-retail", name: "Northwind Retail", hubProject: null as string | null },
  campaign: { id: "", title: "Spring card launch", spaceId: "" },
}));

vi.mock("@/lib/session", () => ({ currentSession: async () => h.session }));
vi.mock("@/db/client", async () => {
  const { drizzle: d } = await import("drizzle-orm/node-postgres");
  const s = await import("@/db/schema");
  return { db: () => (h.pool ? d(h.pool, { schema: s }) : ({} as never)) };
});
vi.mock("@/lib/access/guard", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/access/guard")>()),
  refuseWithout: async () => null,
}));
vi.mock("@/lib/guard", () => ({
  guardSpaceRow: async () => ({ ok: true, session: h.session, role: h.role, space: h.space }),
  guardCampaign: async () => ({ ok: true, session: h.session, role: h.role, campaign: h.campaign }),
}));

const NOW = new Date("2026-11-27T10:00:00Z");
const asset = (over: Partial<CatalogAsset> = {}): CatalogAsset => ({
  id: randomUUID(),
  name: "spring-card-kv-4x5-v7.png",
  contentType: "image/png",
  size: 2_100_000,
  origin: "upload",
  tags: [],
  collections: [],
  createdAt: NOW.toISOString(),
  locked: false,
  licence: null,
  expiresAt: null,
  channels: [],
  regions: [],
  ...over,
});

describe("the rights of an asset", () => {
  it("is none without a licence, ok when perpetual or far off, soon within 30 days, expired after its last day", () => {
    expect(rightsState(asset(), NOW)).toBe("none");
    expect(rightsState(asset({ licence: "Own shoot" }), NOW)).toBe("ok");
    expect(rightsState(asset({ licence: "Stock", expiresAt: "2027-06-01T23:59:59.999Z" }), NOW)).toBe("ok");
    expect(rightsState(asset({ licence: "Stock", expiresAt: "2026-12-09T23:59:59.999Z" }), NOW)).toBe("soon");
    expect(rightsState(asset({ licence: "Talent release", expiresAt: "2026-10-31T23:59:59.999Z" }), NOW)).toBe("expired");
  });

  it("refuses only an asset whose rights ran out, naming the day", () => {
    expect(unusableReason("a.png", asset(), NOW)).toBeNull();
    expect(unusableReason("a.png", asset({ licence: "Stock", expiresAt: "2026-12-09T23:59:59.999Z" }), NOW)).toBeNull();
    expect(unusableReason("model-release.jpg", asset({ licence: "Talent release", expiresAt: "2026-10-31T23:59:59.999Z" }), NOW)).toBe(
      "the usage rights of model-release.jpg ran out on 2026-10-31",
    );
  });

  it("parses a rights form: the expiry runs to the end of its day, a licence needs a channel and a region, no licence clears all", () => {
    expect(parseRights({ licence: " Stock,  extended ", expiresAt: "2026-12-09", channels: ["Social", "web", "web"], regions: ["Vietnam"] })).toEqual({
      ok: true,
      rights: { licence: "Stock, extended", expiresAt: "2026-12-09T23:59:59.999Z", channels: ["social", "web"], regions: ["vietnam"] },
    });
    expect(parseRights({ licence: "Own", expiresAt: "", channels: ["video"], regions: ["worldwide"] })).toMatchObject({ ok: true, rights: { expiresAt: null } });
    expect(parseRights({ licence: "Own", channels: [], regions: ["vietnam"] })).toMatchObject({ ok: false });
    expect(parseRights({ licence: "Own", channels: ["billboard"], regions: ["vietnam"] })).toEqual({ ok: false, error: "unknown channel billboard" });
    expect(parseRights({ licence: "Own", expiresAt: "31/12/2026", channels: ["web"], regions: ["vietnam"] })).toMatchObject({ ok: false });
    expect(parseRights({ licence: "", channels: ["web"] })).toEqual({ ok: true, rights: { licence: null, expiresAt: null, channels: [], regions: [] } });
  });

  it("gives a generated asset owned, perpetual rights", () => {
    expect(rightsState(GENERATED_RIGHTS, NOW)).toBe("ok");
  });
});

describe("the redacted prompt of the provenance", () => {
  it("masks locked asset names, people named, e-mail addresses and long numbers", () => {
    const out = redactPrompt("Teal card on sand,  northwind-logo-master.svg top left, by Minh Le, mail minh@lumenops.example, acct 9704123412341234", {
      locked: ["northwind-logo-master.svg"],
      names: ["Minh Le"],
    });
    expect(out).toBe("Teal card on sand, [LOCKED] top left, by [NAME REMOVED], mail [EMAIL], acct [NUMBER]");
  });

  it("caps the length", () => {
    expect(redactPrompt("x ".repeat(2000)).length).toBeLessThanOrEqual(1000);
  });
});

describe("the catalog", () => {
  const list = [
    asset({ name: "kv.png", licence: "Own", tags: ["spring"], collections: ["c1"] }),
    asset({ name: "cafe.jpg", licence: "Stock", expiresAt: "2026-12-09T23:59:59.999Z", tags: ["stock"] }),
    asset({ name: "model.jpg", licence: "Talent", expiresAt: "2026-10-31T23:59:59.999Z" }),
    asset({ name: "=cmd|calc.jpg" }),
  ];

  it("filters by words, rights state, collection, tag and what needs rights", () => {
    expect(filterCatalog(list, { q: "#spring" }, NOW).map((a) => a.name)).toEqual(["kv.png"]);
    expect(filterCatalog(list, { rights: "soon" }, NOW).map((a) => a.name)).toEqual(["cafe.jpg"]);
    expect(filterCatalog(list, { collection: "c1" }, NOW)).toHaveLength(1);
    expect(filterCatalog(list, { tag: "stock" }, NOW).map((a) => a.name)).toEqual(["cafe.jpg"]);
    expect(filterCatalog(list, { needs: true }, NOW).map((a) => a.name)).toEqual(["model.jpg", "=cmd|calc.jpg"]);
    expect(rightsCounts(list, NOW)).toEqual({ ok: 1, soon: 1, expired: 1, none: 1, total: 4, needs: 2 });
  });

  it("exports CSV with the state of the day, and no cell a spreadsheet would run", () => {
    const csv = catalogCsv(list, NOW).split("\r\n");
    expect(csv[0]).toBe("id,name,type,origin,rights,licence,expires,channels,regions,tags,collections");
    expect(csv[1]).toContain(",ok,Own,perpetual,");
    expect(csv[3]).toContain(",expired,Talent,2026-10-31,");
    expect(csv[4]).toContain(",'=cmd|calc.jpg,");
  });

  it("parses bulk actions and cleans tags", () => {
    const ids = [randomUUID(), randomUUID()];
    expect(parseBulk({ ids, action: { kind: "tag", tag: "#Spring Launch" } })).toEqual({ ok: true, ids, action: { kind: "tag", tag: "spring-launch" } });
    expect(parseBulk({ ids: [], action: { kind: "tag", tag: "x" } })).toMatchObject({ ok: false });
    expect(parseBulk({ ids, action: { kind: "rights", rights: { licence: "Own", channels: [], regions: [] } } })).toMatchObject({ ok: false });
    expect(parseBulk({ ids, action: { kind: "delete" } })).toMatchObject({ ok: false });
    expect(cleanTag("  ##Tết 2027! ")).toBe("tết-2027");
  });
});

// The connector seam: an input asset whose rights ran out never leaves; what a call makes keeps its provenance.

const approval = { by: "reviewer", at: "2026-10-01T00:00:00Z" };
const approved = (id: string): Governance => ({ ...blankGovernance(id), itApproval: approval, legalApproval: approval, regionApproval: connectorById(id)?.regionGate ? approval : null });

function memoryStore() {
  const calls: CallRecord[] = [];
  const store: ConnectorStore = {
    governance: async (c) => (c === "firefly" ? approved(c) : blankGovernance(c)),
    hasKey: async (c) => c === "firefly",
    credentials: async (c) => (c === "firefly" ? { apiKey: "fake-key-firefly" } : null),
    spaceEnabled: async () => true,
    route: async (slot) => fixtureRoute(slot),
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
  return { store, calls };
}

const EXPIRED = "6f1c2a7e-0b0c-4c8e-9d61-2f3b4c5d6e7f";
const SPACE = "0e2b9f1c-1111-4c8e-9d61-2f3b4c5d6e7f";

function depsOf(store: ConnectorStore, seen: { prompt: string }[], ingested: Provenance[]) {
  const adapter: Adapter = {
    id: "firefly",
    async submit(req) {
      seen.push({ prompt: req.prompt });
      return { state: "done", outputs: [{ kind: "bytes", bytes: new Uint8Array([1]), contentType: "image/png" }], usage: { units: 1, costUsd: 0.04 } } satisfies Step;
    },
    webhook: () => null,
  };
  const deps: ServiceDeps = {
    store,
    hub: async (_path: string, init: RequestInit) => {
      const text = (JSON.parse(String(init.body)) as { text: string }).text;
      return Response.json({ mode: "redact", blocked: false, text, findings: [] } satisfies Inspection);
    },
    http: (async () => {
      throw new Error("no network in tests");
    }) as typeof fetch,
    adapters: { firefly: adapter },
    ingest: async (outputs, into) => {
      if (into.provenance) ingested.push(into.provenance);
      return outputs.map((_, i) => `asset-${i + 1}`);
    },
    emit: async () => {},
    lockedAssets: async () => [{ id: "lock-1", objectKey: `spaces/${SPACE}/lock-1/northwind-logo-master.svg`, name: "northwind-logo-master.svg", ruleId: "r", ruleTitle: "Northwind logo" }],
    unusableAssets: async (_space, ids) => ids.filter((id) => id === EXPIRED).map((id) => ({ id, name: "model.jpg", reason: "the usage rights of model.jpg ran out on 2026-10-31" })),
    now: () => NOW,
  };
  return deps;
}

const call = (extra: Partial<CallInput> = {}): CallInput => ({
  slot: "visual.key_visual",
  spaceId: SPACE,
  hubProject: "lumen-demo",
  campaignId: "campaign-1",
  prompt: "a lantern festival key visual, warm light",
  level: "internal",
  login: "designer",
  memberId: "member-1",
  ...extra,
});

describe("governedCall and usage rights", () => {
  it("refuses an input asset whose rights ran out, before the DLP inspection or any connector", async () => {
    const { store, calls } = memoryStore();
    const seen: { prompt: string }[] = [];
    const r = await governedCall(depsOf(store, seen, []), call({ inputAssetIds: [EXPIRED] }));
    expect(r).toMatchObject({ status: "refused", message: "the usage rights of model.jpg ran out on 2026-10-31" });
    expect(seen).toHaveLength(0);
    expect(calls).toMatchObject([{ status: "refused", reason: "rights_expired", costUsd: 0 }]);
  });

  it("refuses the same asset given as the input image", async () => {
    const { store } = memoryStore();
    const seen: { prompt: string }[] = [];
    const url = `https://media.lumenops.example/spaces/${SPACE}/${EXPIRED}/model.jpg?X-Amz-Signature=fake`;
    expect((await governedCall(depsOf(store, seen, []), call({ request: { imageUrl: url } }))).status).toBe("refused");
    expect(seen).toHaveLength(0);
  });

  it("lets a call with cleared inputs through and keeps the flow, node, model and redacted prompt", async () => {
    const { store } = memoryStore();
    const seen: { prompt: string }[] = [];
    const ingested: Provenance[] = [];
    const r = await governedCall(
      depsOf(store, seen, ingested),
      call({
        inputAssetIds: [randomUUID()],
        prompt: "teal card, contact minh@lumenops.example",
        origin: { flow: { id: "flow-1", name: "Spring card KV" }, node: { id: "n6", label: "Compose" } },
      }),
    );
    expect(r.status).toBe("ok");
    expect(seen).toHaveLength(1);
    expect(ingested).toEqual([
      expect.objectContaining({
        connector: "firefly",
        model: expect.any(String),
        slot: "visual.key_visual",
        flow: { id: "flow-1", name: "Spring card KV" },
        node: { id: "n6", label: "Compose" },
        prompt: "teal card, contact [EMAIL]",
      }),
    ]);
  });
});

// The store and the routes on PostgreSQL.

const admin = process.env.TEST_DATABASE_URL;
const scratch = `cw_test_${randomUUID().replace(/-/g, "").slice(0, 12)}`;

describe.skipIf(!admin)("assets store and routes on PostgreSQL", () => {
  let adminPool: Pool;
  const db = () => drizzle(h.pool!, { schema });
  const ids: Record<string, string> = {};
  const ctx = (params: Record<string, string>) => ({ params: Promise.resolve(params) }) as never;
  const req = (method: string, body?: unknown) =>
    new Request("https://app.test/x", {
      method,
      headers: { host: "app.test", ...(method === "GET" ? {} : { origin: "https://app.test", "content-type": "application/json" }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  const addAsset = async (name: string, rights: Partial<typeof schema.assets.$inferInsert> = {}) => {
    const id = randomUUID();
    await db()
      .insert(schema.assets)
      .values({ id, spaceId: ids.space!, objectKey: `spaces/${ids.space}/${id}/${name}`, name, contentType: "image/png", size: 10, status: "ready", createdBy: ids.member!, ...rights });
    return id;
  };

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    h.pool = new Pool({ connectionString: url.toString(), max: 4 });
    await migrate(drizzle(h.pool), { migrationsFolder: "drizzle" });
    const [space] = await db().insert(schema.spaces).values({ slug: "northwind-retail", name: "Northwind Retail" }).returning();
    const [m] = await db().insert(schema.members).values({ hubLogin: "linh.tran", displayName: "Linh Tran" }).returning();
    await db().insert(schema.spaceMembers).values({ spaceId: space!.id, memberId: m!.id, role: "team_lead" });
    const [c] = await db().insert(schema.campaigns).values({ spaceId: space!.id, title: "Spring card launch", sop: "key-visual", createdBy: m!.id }).returning();
    await db().insert(schema.creativeSteps).values({ campaignId: c!.id, step: "angle", payload: {}, score: PASS_MARK });
    ids.space = space!.id;
    ids.member = m!.id;
    ids.campaign = c!.id;
    h.space = { ...h.space, id: space!.id };
    h.campaign = { ...h.campaign, id: c!.id, spaceId: space!.id };
    ids.kv = await addAsset("kv.png", { licence: "Own", channels: ["social"], regions: ["vietnam"] });
    ids.model = await addAsset("model.jpg", { licence: "Talent release", rightsExpiresAt: new Date("2026-10-31T23:59:59.999Z"), channels: ["social"], regions: ["vietnam"] });
    ids.old = await addAsset("moodboard.jpg");
  });

  afterAll(async () => {
    await h.pool?.end();
    h.pool = null;
    await adminPool.query(`DROP DATABASE IF EXISTS ${scratch} WITH (FORCE)`);
    await adminPool.end();
  });

  it("lists the expired asset as unusable, and neither the cleared one nor one with no rights recorded", async () => {
    const { unusableAssets } = await import("@/lib/assets/store");
    const out = await unusableAssets(db(), ids.space!, [ids.kv!, ids.model!, ids.old!]);
    expect(out.map((u) => u.id)).toEqual([ids.model]);
    expect(out[0]!.reason).toMatch(/model\.jpg ran out/);
  });

  it("refuses a new version made of an expired asset with 422, and takes a cleared one", async () => {
    const { POST } = await import("@/app/api/campaigns/[id]/versions/route");
    h.role = "member";
    const refused = await POST(req("POST", { format: "kv", assetId: ids.model }), ctx({ id: ids.campaign! }));
    expect(refused.status).toBe(422);
    expect(await refused.json()).toMatchObject({ code: "rights_expired" });
    const made = await POST(req("POST", { format: "kv", assetId: ids.kv }), ctx({ id: ids.campaign! }));
    expect(made.status).toBe(201);
  });

  it("keeps an expired asset out of the Flow's compose node, as the base or as the lock's master", async () => {
    const { flowRunDeps } = await import("@/lib/flow/server");
    const { loadCampaign } = await import("@/lib/create/store");
    const campaign = (await loadCampaign(db(), ids.campaign!))!;
    const deps = await flowRunDeps(db(), campaign, { session: h.session, memberId: ids.member!, hub: null }, []);
    const v = { logoAssetId: null, copy: ["Spring"], placement: "bottom-left", aspect: "4:5", title: "KV" };
    expect(await deps.compose({ ...v, base: { kind: "asset", assetId: ids.model! } })).toEqual({ kind: "failed", error: "the usage rights of model.jpg ran out on 2026-10-31" });
    expect(await deps.compose({ ...v, base: null, logoAssetId: ids.model! })).toMatchObject({ kind: "failed", error: expect.stringContaining("model.jpg") });
  });

  it("sets rights in bulk for a team lead, with an audit row, and refuses a member", async () => {
    const { POST } = await import("@/app/api/spaces/[slug]/assets/bulk/route");
    const body = { ids: [ids.old, ids.model], action: { kind: "rights", rights: { licence: "Stock, extended", expiresAt: "2027-12-31", channels: ["web"], regions: ["vietnam"] } } };
    h.role = "member";
    expect((await POST(req("POST", body), ctx({ slug: "northwind-retail" }))).status).toBe(403);
    h.role = "team_lead";
    const ok = await POST(req("POST", body), ctx({ slug: "northwind-retail" }));
    expect(await ok.json()).toEqual({ changed: 2 });
    const [row] = await db().select().from(schema.assets).where(eq(schema.assets.id, ids.old!));
    expect(row).toMatchObject({ licence: "Stock, extended", channels: ["web"], regions: ["vietnam"], rightsSetBy: "Linh Tran" });
    const audits = await db().select().from(schema.auditLog).where(and(eq(schema.auditLog.category, "assets"), eq(schema.auditLog.action, "rights.set")));
    expect(audits).toHaveLength(1);
    expect(audits[0]!.detail).toMatchObject({ assetIds: expect.arrayContaining([ids.old, ids.model]) });
    // Renewed, the asset makes a version again.
    const { unusableAssets } = await import("@/lib/assets/store");
    expect(await unusableAssets(db(), ids.space!, [ids.model!], new Date("2026-11-27T10:00:00Z"))).toEqual([]);
  });

  it("tags, collects, searches the catalog and gives the usage per campaign", async () => {
    const bulk = (await import("@/app/api/spaces/[slug]/assets/bulk/route")).POST;
    const cols = (await import("@/app/api/spaces/[slug]/assets/collections/route")).POST;
    h.role = "member";
    const col = (await (await cols(req("POST", { name: "Spring card launch" }), ctx({ slug: "northwind-retail" }))).json()) as { id: string };
    expect((await (await bulk(req("POST", { ids: [ids.kv], action: { kind: "tag", tag: "Spring" } }), ctx({ slug: "northwind-retail" }))).json())).toEqual({ changed: 1 });
    expect((await (await bulk(req("POST", { ids: [ids.kv, ids.old], action: { kind: "collect", collectionId: col.id } }), ctx({ slug: "northwind-retail" }))).json())).toEqual({ changed: 2 });
    const { catalogOf, assetDetail } = await import("@/lib/assets/store");
    const cat = await catalogOf(db(), ids.space!);
    expect(cat.collections).toEqual([{ id: col.id, name: "Spring card launch", count: 2 }]);
    expect(cat.tags).toEqual([{ tag: "spring", count: 1 }]);
    expect(filterCatalog(cat.assets, { collection: col.id, tag: "spring" }).map((a) => a.name)).toEqual(["kv.png"]);
    const detail = await assetDetail(db(), ids.space!, ids.kv!);
    expect(detail?.usage).toEqual([{ campaignId: ids.campaign, title: "Spring card launch", versions: 1, placements: 0 }]);
    expect(detail?.approver).toBeNull();
  });

  it("refuses a member who sets rights on one asset, and lets them change its tags", async () => {
    const { PATCH } = await import("@/app/api/spaces/[slug]/assets/[id]/route");
    h.role = "member";
    expect((await PATCH(req("PATCH", { rights: { licence: "Own", channels: ["web"], regions: ["vietnam"] } }), ctx({ slug: "northwind-retail", id: ids.kv! }))).status).toBe(403);
    const ok = await PATCH(req("PATCH", { tags: ["kv", "spring"] }), ctx({ slug: "northwind-retail", id: ids.kv! }));
    expect(((await ok.json()) as { asset: { tags: string[] } }).asset.tags.sort()).toEqual(["kv", "spring"]);
  });

  it("keeps an expired asset out of a brand lock", async () => {
    const { unusableAssets } = await import("@/lib/assets/store");
    const gone = await addAsset("old-logo.svg", { licence: "Agency licence", rightsExpiresAt: new Date("2025-01-01T23:59:59.999Z"), channels: ["web"], regions: ["vietnam"] });
    const { POST } = await import("@/app/api/spaces/[slug]/rules/route");
    h.role = "creative_director";
    const res = await POST(req("POST", { text: "Never redraw the old logo.", assetIds: [gone] }), ctx({ slug: "northwind-retail" }));
    expect(res.status).toBe(422);
    expect(await res.json()).toMatchObject({ code: "rights_expired", error: expect.stringContaining("old-logo.svg") });
    expect(await db().select().from(schema.brandRules)).toEqual([]);
    expect(await unusableAssets(db(), ids.space!, [gone])).toHaveLength(1);
  });
});
