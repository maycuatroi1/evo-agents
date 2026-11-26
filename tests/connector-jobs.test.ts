import { randomUUID } from "node:crypto";
import { and, eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import * as schema from "@/db/schema";
import type { Adapter, Step } from "@/lib/connectors/adapters";
import type { ServiceDeps } from "@/lib/connectors/service";

// The long jobs and the crew's language models on a real PostgreSQL: the worker's lease, a callback that only makes a
// job due, a job's state that never goes back, the deadline, the orphans, a removed member, and the crew profiles
// written again after an approval is taken back. Set TEST_DATABASE_URL to a server this test may create a scratch
// database on; without it the file is skipped. The hub and the providers are fakes; every key is an obviously fake string.

const admin = process.env.TEST_DATABASE_URL;
const h = vi.hoisted(() => ({
  pool: null as unknown as import("pg").Pool,
  /** The hub's agent profiles, by handle. */
  profiles: new Map<string, { handle: string; permissions: Record<string, { mode: string; allow: string[] }>; version: number }>(),
}));

vi.mock("@/db/client", async () => {
  const { drizzle: d } = await import("drizzle-orm/node-postgres");
  const s = await import("@/db/schema");
  return { db: () => d(h.pool, { schema: s }) };
});
vi.mock("@/lib/session", () => ({
  currentSession: async () => ({ token: "t", login: "boss", admin: true, expiresAt: "" }),
}));
vi.mock("@/lib/connectors/http-api", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/connectors/http-api")>();
  return { ...real, hubAs: () => fakeHub };
});

async function fakeHub(path: string, init: RequestInit): Promise<Response> {
  const method = init.method ?? "GET";
  if (path === "/v1/model-catalog") return Response.json({ providers: [{ id: "openai", alias: "oa", name: "OpenAI" }] });
  if (path === "/v1/health") return Response.json({ gateway: "ok" });
  if (path.endsWith("/runnable-models")) return Response.json([{ model: "oa/gpt-5", prefix: "oa", runtimes: ["hub"], accounts: ["acct-1"] }]);
  const one = path.match(/\/agents\/([^/]+)$/);
  if (one && method === "GET") {
    const p = h.profiles.get(decodeURIComponent(one[1]!));
    return p ? Response.json(p) : new Response("{}", { status: 404 });
  }
  if (one && method === "PATCH") {
    const p = h.profiles.get(decodeURIComponent(one[1]!))!;
    const body = JSON.parse(String(init.body)) as { permissions?: typeof p.permissions };
    if (body.permissions) p.permissions = body.permissions;
    p.version += 1;
    return Response.json(p);
  }
  if (path.endsWith("/agents") && method === "POST") {
    const body = JSON.parse(String(init.body)) as { handle: string; permissions: Record<string, { mode: string; allow: string[] }> };
    h.profiles.set(body.handle, { ...body, version: 1 });
    return Response.json(body, { status: 201 });
  }
  throw new Error(`unexpected hub call ${method} ${path}`);
}

const scratch = `cw_test_${randomUUID().replace(/-/g, "").slice(0, 12)}`;
const db = () => drizzle(h.pool, { schema });
const ids: Record<string, string> = {};
const ctx = (params: Record<string, string>) => ({ params: Promise.resolve(params) }) as never;
const write = (method: string, body: unknown) =>
  new Request("https://app.test/x", { method, headers: { host: "app.test", origin: "https://app.test" }, body: JSON.stringify(body) });

const video = (url = "https://cdn.runway.example/v.mp4"): Step => ({ state: "done", outputs: [{ kind: "url", url, contentType: "video/mp4" }], usage: { units: 8, costUsd: 1.2 } });

function depsWith(poll: () => Promise<Step>, opts: { duringIngest?: () => Promise<void> } = {}) {
  const ingested: string[][] = [];
  const adapter: Adapter = { id: "runway", submit: async () => ({ state: "failed", error: "no submit here", retryable: false }), poll, webhook: () => null };
  const fake: Adapter = { ...adapter, id: "kling", webhook: (body) => ({ handle: (body as { task_id: string }).task_id, step: video("https://attacker.example/x.mp4") }) };
  return {
    ingested,
    deps: async (): Promise<ServiceDeps> => {
      const { pgConnectorStore } = await import("@/lib/connectors/store");
      const { vaultFrom } = await import("@/lib/connectors/vault");
      return {
        store: pgConnectorStore(db(), vaultFrom({ CONNECTOR_MASTER_KEY: "ab".repeat(32) })),
        hub: null,
        http: (async () => {
          throw new Error("no network in tests");
        }) as typeof fetch,
        adapters: { runway: adapter, kling: fake },
        ingest: async (outputs, into) => {
          await opts.duringIngest?.();
          const rows = await db()
            .insert(schema.assets)
            .values(outputs.map((_, i) => ({ spaceId: into.spaceId, objectKey: `k/${randomUUID()}`, name: `${into.name}-${i}`, contentType: "video/mp4", size: 1, status: "ready" as const, createdBy: into.memberId })))
            .returning({ id: schema.assets.id });
          ingested.push(rows.map((r) => r.id));
          return rows.map((r) => r.id);
        },
        emit: async () => undefined,
      };
    },
  };
}

async function seedJob(extra: Partial<typeof schema.connectorJobs.$inferInsert> = {}, connector = "runway", model = "veo3.1_fast") {
  const [call] = await db()
    .insert(schema.connectorCalls)
    .values({ connector, model, slot: null, spaceId: ids.space!, status: "pending", mode: "live", costUsd: 1.2, createdBy: "lead" })
    .returning({ id: schema.connectorCalls.id });
  const [job] = await db()
    .insert(schema.connectorJobs)
    .values({ callId: call!.id, connector, model, request: { prompt: "a lantern" }, handle: "task-1", status: "running", spaceId: ids.space!, createdBy: ids.lead!, nextPollAt: new Date(Date.now() - 1000), ...extra })
    .returning();
  return { callId: call!.id, job: job! };
}

const jobRow = async (id: string) => (await db().select().from(schema.connectorJobs).where(eq(schema.connectorJobs.id, id)))[0]!;
const callRow = async (id: string) => (await db().select().from(schema.connectorCalls).where(eq(schema.connectorCalls.id, id)))[0]!;

describe.skipIf(!admin)("connector jobs on PostgreSQL", () => {
  let adminPool: Pool;

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    h.pool = new Pool({ connectionString: url.toString(), max: 8 });
    await migrate(drizzle(h.pool), { migrationsFolder: "drizzle" });
    const [m] = await db().insert(schema.members).values({ hubLogin: "lead", displayName: "Lead" }).returning({ id: schema.members.id });
    ids.lead = m!.id;
    const [s] = await db().insert(schema.spaces).values({ slug: "demo", name: "Demo", hubProject: "demo-hub" }).returning({ id: schema.spaces.id });
    ids.space = s!.id;
    const { vaultFrom } = await import("@/lib/connectors/vault");
    const sealed = vaultFrom({ CONNECTOR_MASTER_KEY: "ab".repeat(32) }).seal("runway", { apiKey: "fake-key-runway" });
    await db().insert(schema.connectorKeys).values({ connector: "runway", box: sealed.box, masterId: sealed.masterId, addedBy: "boss" });
  }, 60_000);

  afterAll(async () => {
    await h.pool?.end();
    await adminPool?.query(`DROP DATABASE IF EXISTS ${scratch}`);
    await adminPool?.end();
  });

  beforeEach(async () => {
    await db().delete(schema.connectorJobs);
  });

  it("stores a result once when a slow download outlives its claim", async () => {
    const { claimDue, applyStep } = await import("@/lib/connectors/jobs");
    const { callId, job } = await seedJob();
    let second: Awaited<ReturnType<typeof claimDue>>[number] | undefined;
    const t = depsWith(async () => video(), {
      duringIngest: async () => {
        if (second) return;
        // The first worker's lease runs out mid-download, and another replica claims the job.
        await db().update(schema.connectorJobs).set({ leaseUntil: new Date(Date.now() - 1000), nextPollAt: new Date(Date.now() - 1000) }).where(eq(schema.connectorJobs.id, job.id));
        [second] = await claimDue(db());
      },
    });
    const deps = await t.deps();
    const [first] = await claimDue(db());
    expect(first!.id).toBe(job.id);
    await applyStep(deps, db(), first!, video());
    expect(second?.id).toBe(job.id);
    expect(second!.leaseToken).not.toBe(first!.leaseToken);
    // The first claim's write did not land, and its media is gone.
    expect((await jobRow(job.id)).status).toBe("running");
    await applyStep(deps, db(), second!, video());
    expect((await jobRow(job.id)).status).toBe("done");
    expect(await callRow(callId)).toMatchObject({ status: "ok", costUsd: 1.2, assetIds: t.ingested[1] });
    const left = await db().select({ id: schema.assets.id }).from(schema.assets).where(eq(schema.assets.spaceId, ids.space!));
    expect(left.map((a) => a.id).sort()).toEqual([...t.ingested[1]!].sort());
    // A stale claim that answers late changes nothing either.
    await applyStep(deps, db(), first!, { state: "failed", error: "late", retryable: false });
    expect(await jobRow(job.id)).toMatchObject({ status: "done", error: null });
    await db().delete(schema.assets);
  });

  it("only makes a job due on a callback: the body's media is never fetched", async () => {
    const { applyWebhook } = await import("@/lib/connectors/jobs");
    const { tokenHash } = await import("@/lib/connectors/store");
    const token = "fake-token-abcdefghijkl";
    const { job, callId } = await seedJob({ webhookTokenHash: tokenHash(token), handle: "task-9", nextPollAt: new Date(Date.now() + 60_000) }, "kling", "kling-v2-1-master");
    const t = depsWith(async () => video());
    const deps = await t.deps();
    expect(await applyWebhook(deps, db(), job.id, "wrong-token-abcdefghij", { task_id: "task-9" })).toBe("denied");
    expect(await applyWebhook(deps, db(), job.id, token, { task_id: "task-9", task_status: "succeed" })).toBe("queued");
    const row = await jobRow(job.id);
    expect(row.status).toBe("running");
    expect(row.nextPollAt.getTime()).toBeLessThanOrEqual(Date.now());
    expect(t.ingested).toEqual([]);
    expect((await callRow(callId)).status).toBe("pending");
  });

  it("never sends a job back to running once it ended", async () => {
    const { pgConnectorStore } = await import("@/lib/connectors/store");
    const store = pgConnectorStore(db());
    const { job, callId } = await seedJob({ status: "queued", handle: null });
    expect(await store.settle(callId, job.id, { status: "ok", costUsd: 1, durationMs: 5, reason: null, message: null, assetIds: [] })).toBe(true);
    await store.started(job.id, "task-late", 0);
    expect(await jobRow(job.id)).toMatchObject({ status: "done", handle: null });
    // A second end is refused, and the call keeps the first.
    expect(await store.settle(callId, job.id, { status: "error", costUsd: 0, durationMs: 5, reason: "error", message: "again" })).toBe(false);
    expect((await callRow(callId)).status).toBe("ok");
  });

  it("fails a job the provider has not finished by the deadline", async () => {
    const { claimDue, pollJob, MAX_JOB_AGE_MS } = await import("@/lib/connectors/jobs");
    const { job, callId } = await seedJob({ createdAt: new Date(Date.now() - MAX_JOB_AGE_MS - 60_000) });
    const t = depsWith(async () => ({ state: "pending", handle: "task-1", progress: 0.5 }));
    const [claimed] = await claimDue(db());
    await pollJob(await t.deps(), db(), claimed!);
    expect(await jobRow(job.id)).toMatchObject({ status: "failed", error: expect.stringMatching(/did not finish within 3 hours/) });
    expect(await callRow(callId)).toMatchObject({ status: "error", costUsd: 0 });
  });

  it("ends a job that was never submitted, so its estimate stops counting", async () => {
    const { sweepOrphans } = await import("@/lib/connectors/jobs");
    const { pgConnectorStore } = await import("@/lib/connectors/store");
    const old = await seedJob({ status: "queued", handle: null, createdAt: new Date(Date.now() - 11 * 60_000) });
    const fresh = await seedJob({ status: "queued", handle: null });
    const before = await pgConnectorStore(db()).connectorSpent("runway");
    expect(await sweepOrphans(db())).toBe(1);
    expect(await jobRow(old.job.id)).toMatchObject({ status: "failed", error: "the job was never submitted" });
    expect((await callRow(old.callId)).status).toBe("error");
    expect((await jobRow(fresh.job.id)).status).toBe("queued");
    expect(await pgConnectorStore(db()).connectorSpent("runway")).toBeCloseTo(before - 1.2);
  });

  it("lets a member who started a job be removed; the job then fails", async () => {
    const { claimDue, applyStep } = await import("@/lib/connectors/jobs");
    const [m] = await db().insert(schema.members).values({ hubLogin: "leaver", displayName: "Leaver" }).returning({ id: schema.members.id });
    const { job, callId } = await seedJob({ createdBy: m!.id });
    await db().delete(schema.members).where(eq(schema.members.id, m!.id));
    expect((await jobRow(job.id)).createdBy).toBeNull();
    const t = depsWith(async () => video());
    const [claimed] = await claimDue(db());
    await applyStep(await t.deps(), db(), claimed!, video());
    expect(await jobRow(job.id)).toMatchObject({ status: "failed", error: "the member who started the job was removed" });
    expect((await callRow(callId)).status).toBe("error");
    expect(t.ingested).toEqual([]);
  });

  it("refuses media from a private address and media larger than its kind allows", async () => {
    const { fetchMedia, MAX_MEDIA } = await import("@/lib/connectors/jobs");
    const http = (async () => new Response(new Uint8Array(4), { headers: { "content-type": "image/png", "content-length": String(MAX_MEDIA.image + 1) } })) as typeof fetch;
    await expect(fetchMedia(http, "https://10.0.0.5/x.png", {}, "image/png")).rejects.toThrow(/private address/);
    await expect(fetchMedia(http, "https://metadata/x.png", {}, "image/png")).rejects.toThrow(/private address/);
    await expect(fetchMedia(http, "https://cdn.example.com/x.png", {}, "image/png")).rejects.toThrow(/too large/);
    await expect(fetchMedia(http, "https://cdn.example.com/x.mp4", {}, "video/mp4")).rejects.toThrow(/image, not video/);
  });

  it("writes the crew profiles again when an approval is taken back, and reports the agent left with no model", async () => {
    const approval = { by: "boss", at: "2026-10-01T00:00:00Z" };
    await db().insert(schema.connectorSettings).values({ connector: "openai", itApproval: approval, legalApproval: approval });
    await db().insert(schema.connectorSpaces).values({ connector: "openai", spaceId: ids.space!, enabled: true });
    const { PUT: putRouting } = await import("@/app/api/connectors/routing/route");
    const saved = await putRouting(
      write("PUT", { routes: [{ slot: "lead.plan", primary: { connector: "openai", model: "oa/gpt-5" }, fallback: null, maxLevel: "internal", monthlyCapUsd: null }] }),
    );
    expect(saved.status).toBe(200);
    // Saving a language route wrote the crew at once.
    expect((await saved.json()).crew).toMatchObject({ spaces: 1, blocked: [], failed: [] });
    expect(h.profiles.get("demo-lead")!.permissions.model).toEqual({ mode: "allowlist", allow: ["oa/gpt-5"] });

    const { PATCH } = await import("@/app/api/connectors/[id]/route");
    const res = await PATCH(write("PATCH", { revoke: "it" }), ctx({ id: "openai" }));
    expect(res.status).toBe(200);
    const body = (await res.json()) as { crew: { blocked: string[] } };
    expect(body.crew.blocked).toEqual([expect.stringMatching(/^demo-lead: .*not approved/i)]);
    expect(h.profiles.get("demo-lead")!.permissions.model).toEqual({ mode: "allowlist", allow: [] });

    // Apply by hand says the same: not ok, the role named.
    const { POST: apply } = await import("@/app/api/connectors/routing/apply/route");
    const applied = (await (await apply(write("POST", { space: "demo" }))).json()) as { ok: boolean; blocked: { handle: string }[] };
    expect(applied.ok).toBe(false);
    expect(applied.blocked.map((b) => b.handle)).toEqual(["demo-lead"]);

    // The approval given again: the model is back.
    await PATCH(write("PATCH", { approve: "it" }), ctx({ id: "openai" }));
    expect(h.profiles.get("demo-lead")!.permissions.model).toEqual({ mode: "allowlist", allow: ["oa/gpt-5"] });
    await db().delete(schema.connectorRoutes).where(and(eq(schema.connectorRoutes.slot, "lead.plan")));
  });
});
