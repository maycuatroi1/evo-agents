import { randomUUID } from "node:crypto";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import * as schema from "@/db/schema";
import { brainHash, renderBrain } from "@/lib/brain/document";

// The routes behind the review findings of the sign-off and the Curator, run on a real PostgreSQL: the races need its
// locks and unique indexes. Set TEST_DATABASE_URL to a server this test may create a scratch database on, for example
// postgresql://postgres:test@127.0.0.1:55432/postgres; without it the file is skipped.

const admin = process.env.TEST_DATABASE_URL;
const h = vi.hoisted(() => ({
  pool: null as unknown as import("pg").Pool,
  login: "lead",
  role: "cmo",
  hubCalls: 0,
  findings: [] as { kind: string; count: number }[],
  /** Runs between the route's check for an open cycle and its insert: where a second request lands in a race. */
  meanwhile: null as null | (() => Promise<void>),
  /** Answers the hub's calls when set; the DLP inspection otherwise. */
  hub: null as null | ((path: string, init?: RequestInit) => Promise<Response>),
}));

vi.mock("@/db/client", async () => {
  const { drizzle: d } = await import("drizzle-orm/node-postgres");
  const s = await import("@/db/schema");
  return { db: () => d(h.pool, { schema: s }) };
});
vi.mock("@/lib/session", () => ({
  currentSession: async () => ({ token: "t", login: h.login, admin: false, expiresAt: "" }),
}));
vi.mock("@/lib/guard", async () => {
  const { db } = await import("@/db/client");
  const { loadCampaign } = await import("@/lib/create/store");
  const { spaces } = await import("@/db/schema");
  const { eq: same } = await import("drizzle-orm");
  const session = () => ({ token: "t", login: h.login, admin: false, expiresAt: "" });
  return {
    guardSpaceRow: async (_req: Request, slug: string) => {
      const [space] = await db().select().from(spaces).where(same(spaces.slug, slug));
      return { ok: true, session: session(), role: h.role, space };
    },
    guardCampaign: async (_req: Request, id: string) => ({ ok: true, session: session(), role: h.role, campaign: await loadCampaign(db(), id) }),
  };
});
vi.mock("@/lib/curator/store", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/curator/store")>();
  return {
    ...real,
    captureSignals: async (...args: Parameters<typeof real.captureSignals>) => {
      const run = h.meanwhile;
      h.meanwhile = null;
      await run?.();
      return real.captureSignals(...args);
    },
  };
});
vi.mock("@/lib/hub-as", () => ({
  hubAs: () => async (path: string, init?: RequestInit) => {
    h.hubCalls += 1;
    if (h.hub) return h.hub(path, init);
    return Response.json({ mode: "redact", blocked: false, text: "", findings: h.findings });
  },
}));

const scratch = `cw_test_${randomUUID().replace(/-/g, "").slice(0, 12)}`;
const ctx = (params: Record<string, string>) => ({ params: Promise.resolve(params) }) as never;
const post = (body: unknown) =>
  new Request("https://app.test/x", { method: "POST", headers: { host: "app.test", origin: "https://app.test" }, body: JSON.stringify(body) });
const get = () => new Request("https://app.test/x", { headers: { host: "app.test" } });
const put = (body: unknown) =>
  new Request("https://app.test/x", { method: "PUT", headers: { host: "app.test", origin: "https://app.test" }, body: JSON.stringify(body) });
const db = () => drizzle(h.pool, { schema });

const ids: Record<string, string> = {};

async function seedCampaign(spaceId: string, status = "draft") {
  const [c] = await db()
    .insert(schema.campaigns)
    .values({ spaceId, title: "Spring launch", sop: "key-visual", status, createdBy: ids.lead! })
    .returning({ id: schema.campaigns.id });
  await db()
    .insert(schema.creativeSteps)
    .values([
      { campaignId: c!.id, step: "context", payload: { notes: "brief" } },
      { campaignId: c!.id, step: "research", payload: { notes: "market" } },
      { campaignId: c!.id, step: "empathy", payload: { notes: "audience" } },
      { campaignId: c!.id, step: "angle", payload: { notes: "angle" }, score: 30 },
    ]);
  return c!.id;
}

async function addVersion(campaignId: string, format: string, version: number, body: string) {
  const [v] = await db()
    .insert(schema.deliverableVersions)
    .values({ campaignId, format, version, body, createdBy: ids.lead! })
    .returning({ id: schema.deliverableVersions.id });
  return v!.id;
}

describe.skipIf(!admin)("review findings on PostgreSQL", () => {
  let adminPool: Pool;

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    h.pool = new Pool({ connectionString: url.toString(), max: 8 });
    await migrate(drizzle(h.pool), { migrationsFolder: "drizzle" });
    for (const login of ["lead", "cd", "cmo"]) {
      const [m] = await db().insert(schema.members).values({ hubLogin: login, displayName: login }).returning({ id: schema.members.id });
      ids[login] = m!.id;
    }
    const [plain] = await db().insert(schema.spaces).values({ slug: "lumen-studio", name: "Lumen Studio" }).returning({ id: schema.spaces.id });
    const [hubbed] = await db()
      .insert(schema.spaces)
      .values({ slug: "lumen-hubbed", name: "Lumen Hubbed", hubProject: "lumen-hub" })
      .returning({ id: schema.spaces.id });
    ids.plain = plain!.id;
    ids.hubbed = hubbed!.id;
    await db()
      .insert(schema.knowledgeLayers)
      .values([1, 2, 3, 4, 5].map((layer) => ({ spaceId: plain!.id, layer, title: `Layer ${layer}`, body: `body ${layer}` })));
  }, 60_000);

  afterAll(async () => {
    await h.pool?.end();
    await adminPool?.query(`DROP DATABASE IF EXISTS ${scratch}`);
    await adminPool?.end();
  });

  beforeEach(() => {
    h.hubCalls = 0;
    h.findings = [];
    h.hub = null;
    h.login = "lead";
    h.role = "cmo";
  });

  it("answers 409, not 500, to new cycles started at once", async () => {
    h.role = "team_lead";
    const { POST } = await import("@/app/api/spaces/[slug]/curator/route");
    // The other request opens its cycle after this one found none open.
    h.meanwhile = async () => {
      await db().insert(schema.curatorCycles).values({ spaceId: ids.plain!, createdBy: ids.lead! });
    };
    const res = await POST(post({}), ctx({ slug: "lumen-studio" }));
    expect(res.status).toBe(409);
    expect((await res.json()).error).toMatch(/already open/);
    await db().update(schema.curatorCycles).set({ status: "rejected" }).where(eq(schema.curatorCycles.spaceId, ids.plain!));

    const answers = await Promise.all(Array.from({ length: 6 }, () => POST(post({}), ctx({ slug: "lumen-studio" }))));
    expect(answers.map((r) => r.status).sort()).toEqual([201, 409, 409, 409, 409, 409]);
    await db().update(schema.curatorCycles).set({ status: "rejected" }).where(eq(schema.curatorCycles.spaceId, ids.plain!));
  });

  it("builds the Curator's approval on a brain edit that lands while it waits", async () => {
    const [cycle] = await db()
      .insert(schema.curatorCycles)
      .values({
        spaceId: ids.plain!,
        step: "replay",
        createdBy: ids.lead!,
        proposal: { addBanned: [{ term: "cheapest", reason: "returned twice" }], leadershipLines: ["Say the price plainly"], prompts: [] },
        replay: { mode: "sandbox", state: "done", verdict: { armA: 1, armB: 2, total: 3, won: true } },
      })
      .returning({ id: schema.curatorCycles.id });
    const { lockBrain, loadBrain, saveBrain } = await import("@/lib/brain/store");
    const space = { id: ids.plain!, name: "Lumen Studio" };

    // An admin's save holds the brain while the approval starts.
    let release!: () => void;
    const held = new Promise<void>((r) => (release = r));
    let locked!: () => void;
    const isLocked = new Promise<void>((r) => (locked = r));
    const edit = db().transaction(async (tx) => {
      await lockBrain(tx, space.id);
      const brain = await loadBrain(tx, space);
      await saveBrain(tx, space.id, { ...brain, layers: brain.layers.map((l) => (l.layer === 1 ? { ...l, body: "edited by the admin" } : l)) });
      locked();
      await held;
    });
    await isLocked;
    h.login = "cd";
    h.role = "creative_director";
    const { POST } = await import("@/app/api/curator/[id]/route");
    const approving = POST(post({ action: "approve" }), ctx({ id: cycle!.id }));
    await new Promise((r) => setTimeout(r, 300));
    release();
    await edit;
    const res = await approving;
    expect(res.status).toBe(200);

    const brain = await loadBrain(db(), space);
    expect(brain.layers.find((l) => l.layer === 1)!.body).toBe("edited by the admin");
    expect(brain.layers.find((l) => l.layer === 5)!.body).toContain("Say the price plainly");
    expect(brain.banned.map((b) => b.term)).toContain("cheapest");
  });

  it("takes an approved campaign back to review when a new version opens a new round, and back on undo", async () => {
    const campaign = await seedCampaign(ids.plain!, "approved");
    const v1 = await addVersion(campaign, "kv", 1, "Spring is here");
    await db()
      .insert(schema.reviewHistory)
      .values(
        (["team_lead", "creative_director", "cmo"] as const).map((tier, i) => ({
          campaignId: campaign,
          round: 1,
          heads: [v1],
          versionId: v1,
          tier,
          decision: "approved" as const,
          actorId: ids[["lead", "cd", "cmo"][i]!]!,
        })),
      );
    const { POST } = await import("@/app/api/campaigns/[id]/versions/route");
    const saved = await POST(post({ format: "kv", body: "Spring is really here" }), ctx({ id: campaign }));
    expect(saved.status).toBe(201);
    expect((await saved.json()).status).toBe("in_review");
    const status = async () =>
      (await db().select({ s: schema.campaigns.status }).from(schema.campaigns).where(eq(schema.campaigns.id, campaign)))[0]!.s;
    expect(await status()).toBe("in_review");

    const undo = await import("@/app/api/campaigns/[id]/versions/undo/route");
    const undone = await undo.POST(post({ format: "kv" }), ctx({ id: campaign }));
    expect((await undone.json()).status).toBe("approved");
    expect(await status()).toBe("approved");
  });

  it("asks the hub for a DLP inspection only on a check or a signature, and reads the kept one on a view", async () => {
    const campaign = await seedCampaign(ids.hubbed!);
    await addVersion(campaign, "kv", 1, "Open an account today");
    await addVersion(campaign, "social", 2, "Open an account today, social cut");
    const review = await import("@/app/api/campaigns/[id]/review/route");
    const check = await import("@/app/api/campaigns/[id]/review/dlp/route");
    const dlpGate = async (res: Response) => ((await res.json()) as { gates: { key: string; passed: boolean; detail: string }[] }).gates.find((g) => g.key === "dlp")!;

    h.role = "viewer";
    for (let i = 0; i < 3; i++) await review.GET(get(), ctx({ id: campaign }));
    expect(h.hubCalls).toBe(0);
    const unchecked = await dlpGate(await review.GET(get(), ctx({ id: campaign })));
    expect(unchecked).toMatchObject({ passed: false, detail: "not checked yet: run the check" });

    h.role = "team_lead";
    const checked = await dlpGate(await check.POST(post({}), ctx({ id: campaign })));
    expect(h.hubCalls).toBe(1);
    expect(checked.passed).toBe(true);

    h.role = "viewer";
    expect((await dlpGate(await review.GET(get(), ctx({ id: campaign })))).passed).toBe(true);
    expect(h.hubCalls).toBe(1);

    await addVersion(campaign, "kv", 3, "Open an account today, new line");
    const stale = await dlpGate(await review.GET(get(), ctx({ id: campaign })));
    expect(stale).toMatchObject({ passed: false, detail: "the live versions changed since the last check: run the check" });
    expect(h.hubCalls).toBe(1);

    // A signature inspects afresh, so it never signs on a stale check.
    h.role = "team_lead";
    const signed = await review.POST(post({ decision: "approved" }), ctx({ id: campaign }));
    expect(signed.status).toBe(201);
    expect(h.hubCalls).toBe(2);
  });

  it("keeps a Curator approval that lands while an admin edits the brain", async () => {
    const [cycle] = await db()
      .insert(schema.curatorCycles)
      .values({
        spaceId: ids.plain!,
        step: "replay",
        createdBy: ids.lead!,
        proposal: { addBanned: [{ term: "unbeatable", reason: "returned twice" }], leadershipLines: [], prompts: [] },
        replay: { mode: "sandbox", state: "done", verdict: { armA: 1, armB: 2, total: 3, won: true } },
      })
      .returning({ id: schema.curatorCycles.id });
    const brainRoute = await import("@/app/api/spaces/[slug]/brain/route");
    h.role = "cmo";
    const opened = (await (await brainRoute.GET(get(), ctx({ slug: "lumen-studio" }))).json()) as {
      brain: { layers: { layer: number; title: string; body: string }[]; banned: { term: string; reason?: string }[]; standards: unknown[] };
      hash: string;
    };

    // The Creative Director approves the cycle while the CMO has the brain open.
    h.login = "cd";
    h.role = "creative_director";
    const curator = await import("@/app/api/curator/[id]/route");
    expect((await curator.POST(post({ action: "approve" }), ctx({ id: cycle!.id }))).status).toBe(200);

    h.login = "cmo";
    h.role = "cmo";
    const edited = { ...opened.brain, layers: opened.brain.layers.map((l) => (l.layer === 2 ? { ...l, body: "edited by the CMO" } : l)) };
    const saved = await brainRoute.PUT(put({ ...edited, base: opened.hash }), ctx({ slug: "lumen-studio" }));
    expect(saved.status).toBe(409);
    const { loadBrain } = await import("@/lib/brain/store");
    const brain = await loadBrain(db(), { id: ids.plain!, name: "Lumen Studio" });
    expect(brain.banned.map((b) => b.term)).toContain("unbeatable");

    // Reloaded, the CMO's save goes through on top of the approval.
    const fresh = (await (await brainRoute.GET(get(), ctx({ slug: "lumen-studio" }))).json()) as typeof opened;
    const again = { ...fresh.brain, layers: fresh.brain.layers.map((l) => (l.layer === 2 ? { ...l, body: "edited by the CMO" } : l)) };
    expect((await brainRoute.PUT(put({ ...again, base: fresh.hash }), ctx({ slug: "lumen-studio" }))).status).toBe(200);
    // The save is a draft: the agents still read the approved brain until the CMO approves it.
    expect((await loadBrain(db(), { id: ids.plain!, name: "Lumen Studio" })).layers.find((l) => l.layer === 2)!.body).not.toBe("edited by the CMO");
    const review = await import("@/app/api/spaces/[slug]/knowledge/review/route");
    expect((await review.POST(post({ kind: "brain", action: "approve" }), ctx({ slug: "lumen-studio" }))).status).toBe(200);
    const after = await loadBrain(db(), { id: ids.plain!, name: "Lumen Studio" });
    expect(after.banned.map((b) => b.term)).toContain("unbeatable");
    expect(after.layers.find((l) => l.layer === 2)!.body).toBe("edited by the CMO");
    expect((await brainRoute.PUT(put(edited), ctx({ slug: "lumen-studio" }))).status).toBe(400);
  });

  it("keeps a brain change that lands while a sync pulls the hub's brain", async () => {
    const { loadBrain, saveBrain } = await import("@/lib/brain/store");
    const space = { id: ids.hubbed!, name: "Lumen Hubbed" };
    const local = await loadBrain(db(), space);
    await db().update(schema.spaces).set({ brainSyncedHash: brainHash(local), brainSyncedVersion: 1 }).where(eq(schema.spaces.id, space.id));
    const remote = {
      name: space.name,
      layers: [1, 2, 3, 4, 5].map((layer) => ({ layer, title: `Layer ${layer}`, body: `from the hub ${layer}` })),
      banned: [],
      standards: [],
    };
    // The hub has a newer version, and a Curator approval adds a banned term while the sync reads it.
    h.hub = async (_path, init) => {
      if (init?.method !== "GET") return new Response(null, { status: 500 });
      await saveBrain(db(), space.id, { ...local, banned: [{ term: "guaranteed", reason: "returned twice" }] });
      return Response.json({ latest_version: 2, shown: { body: renderBrain(remote) } });
    };
    h.role = "creative_director";
    const sync = await import("@/app/api/spaces/[slug]/brain/sync/route");
    const res = await sync.POST(post({}), ctx({ slug: "lumen-hubbed" }));
    expect(res.status).toBe(409);
    expect((await res.json()).error).toMatch(/changed during the sync/);
    expect((await loadBrain(db(), space)).banned.map((b) => b.term)).toEqual(["guaranteed"]);
    const [row] = await db().select({ v: schema.spaces.brainSyncedVersion }).from(schema.spaces).where(eq(schema.spaces.id, space.id));
    expect(row!.v).toBe(1);
  });
});
