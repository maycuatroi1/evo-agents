import { randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Client, Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import * as controlSchema from "@/db/control/schema";
import * as schema from "@/db/schema";
import type { Mail } from "@/lib/mail";
import type { Org } from "@/lib/tenant/context";
import { masterKeysFrom } from "@/lib/tenant/keys";
import type { StorageAdmin } from "@/lib/tenant/minio";

// Signing an organization up on the root domain: name, slug, address and password; a link to verify the address; then
// the organization is provisioned, the person is its admin and it waits for the platform's approval, its AI closed.
// The pure half always runs; the half on PostgreSQL needs TEST_DATABASE_URL (a role that may create databases and
// roles).

const PG = process.env.TEST_DATABASE_URL;
const h = vi.hoisted(() => ({ org: undefined as unknown }));

vi.mock("next/headers", () => ({
  headers: () => {
    throw new Error("`headers` was called outside a request scope.");
  },
  cookies: () => Promise.resolve({ get: () => undefined }),
}));
vi.mock("@/lib/config", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/config")>();
  return { ...real, config: () => ({ rootDomain: "creative.test", sessionKey: "k", s3: null, render: null }) };
});
vi.mock("@/lib/tenant/request", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/tenant/request")>()),
  currentOrg: async () => {
    if (!h.org) {
      const { NoOrgContextError } = await import("@/lib/tenant/context");
      throw new NoOrgContextError();
    }
    return h.org;
  },
}));

describe("the sign-up's fields", () => {
  it("takes a well-formed slug and refuses a malformed or reserved one", async () => {
    const { slugProblem, RESERVED_SLUGS } = await import("@/lib/platform/signup");
    expect(slugProblem("acme")).toBeNull();
    expect(slugProblem("lumen-retail")).toBeNull();
    for (const bad of ["a", "Acme", "1acme", "acme-", "ac--me", "acme_x", "a".repeat(37)]) expect(slugProblem(bad)).toBe("invalid");
    for (const reserved of ["www", "api", "admin", "platform", "hub", "mail", "signup", "start"]) {
      expect(RESERVED_SLUGS.has(reserved)).toBe(true);
      expect(slugProblem(reserved)).toBe("reserved");
    }
  });

  it("names the first field that is wrong", async () => {
    const { checkSignup, SignupError } = await import("@/lib/platform/signup");
    const ok = { name: "  Acme   Studio ", slug: " Acme ", email: " Mai@Acme.VN ", password: "correct horse battery" };
    expect(checkSignup(ok)).toEqual({ name: "Acme Studio", slug: "acme", email: "mai@acme.vn", password: ok.password, adminName: "mai" });
    const codeOf = (input: typeof ok) => {
      try {
        checkSignup(input);
        return null;
      } catch (e) {
        expect(e).toBeInstanceOf(SignupError);
        return [(e as InstanceType<typeof SignupError>).status, (e as InstanceType<typeof SignupError>).code];
      }
    };
    expect(codeOf({ ...ok, name: "A" })).toEqual([400, "name"]);
    expect(codeOf({ ...ok, slug: "x" })).toEqual([400, "slug"]);
    expect(codeOf({ ...ok, slug: "admin" })).toEqual([409, "slug_reserved"]);
    expect(codeOf({ ...ok, email: "not-an-address" })).toEqual([400, "email"]);
    expect(codeOf({ ...ok, password: "short" })).toEqual([400, "password"]);
  });
});

describe("an organization waiting for approval", () => {
  const pending = { slug: "acme", name: "Acme", status: "pending_approval" } as unknown as Org;
  const active = { ...pending, status: "active" } as Org;

  it("refuses its AI routes with a clear message in both languages", async () => {
    const { aiClosed, aiOpen, PENDING_APPROVAL } = await import("@/lib/tenant/approval");
    expect(aiOpen(pending)).toBe(false);
    expect(aiOpen(active)).toBe(true);
    h.org = pending;
    const res = await aiClosed();
    expect(res?.status).toBe(403);
    const body = (await res!.json()) as { code: string; message: { vi: string; en: string }; error: string };
    expect(body.code).toBe(PENDING_APPROVAL);
    expect(body.message.en).toMatch(/waiting for platform approval/i);
    expect(body.message.vi.length).toBeGreaterThan(0);
    h.org = active;
    expect(await aiClosed()).toBeNull();
    h.org = undefined;
    expect(await aiClosed()).toBeNull();
  });

  it("asks aiClosed() first in every crew, task run, prompt, connector, Flow and Video chat route", () => {
    const gated = [
      "campaigns/[id]/thread/crew",
      "campaigns/[id]/thread/runs",
      "campaigns/[id]/thread/messages",
      "campaigns/[id]/dispatch",
      "spaces/[slug]/generate",
      "campaigns/[id]/flow/run",
      "campaigns/[id]/flow/chat",
      "campaigns/[id]/video/chat",
      "connectors/[id]",
      "connectors/[id]/test",
      "connectors/[id]/key",
      "connectors/[id]/spaces",
      "connectors/routing/apply",
    ];
    for (const route of gated) {
      const src = readFileSync(path.resolve("src/app/api", route, "route.ts"), "utf8");
      expect(src, route).toMatch(/const closed = await aiClosed\(\);\s*if \(closed\) return closed;/);
    }
    // The hub's BFF lets reads through and refuses the rest.
    expect(readFileSync(path.resolve("src/app/api/hub/[...path]/route.ts"), "utf8")).toMatch(/!aiOpen\(org\)/);
  });
});

/** A storage admin that keeps nothing. */
const storage: StorageAdmin = { async ensureBucket() {}, async ensureAccessKey() {} };

describe.skipIf(!PG)("signing up on PostgreSQL (TEST_DATABASE_URL)", () => {
  const run = randomBytes(3).toString("hex");
  const controlName = `cw_test_signup_${run}`;
  const provRole = `cw_test_prov_su_${run}`;
  const provPassword = randomBytes(12).toString("hex");
  const slug = `su-${run}`;
  const master = masterKeysFrom({ PLATFORM_MASTER_KEY: randomBytes(32).toString("hex") });
  const mails: Mail[] = [];
  const made = { dbs: [] as string[], roles: [] as string[] };
  let clock = Date.parse("2026-12-01T09:00:00Z");
  const urlOf = (db: string, user?: string, password?: string) => {
    const u = new URL(PG!);
    u.pathname = `/${db}`;
    if (user) {
      u.username = user;
      u.password = password ?? "";
    }
    return u.toString();
  };
  let controlPool: Pool;
  let control: ReturnType<typeof drizzle<typeof controlSchema>>;
  const admin = async <T>(fn: (c: Client) => Promise<T>): Promise<T> => {
    const c = new Client({ connectionString: PG });
    await c.connect();
    try {
      return await fn(c);
    } finally {
      await c.end();
    }
  };
  const provision = async () => {
    const { pgAdmin } = await import("@/lib/tenant/provision");
    const { migrateDatabase } = await import("@/lib/tenant/provision-env");
    return { control, master, pg: pgAdmin(urlOf("postgres", provRole, provPassword)), storage, migrate: (u: string) => migrateDatabase(u) };
  };
  const startDeps = () => ({ control, sendMail: async (m: Mail) => void mails.push(m), rootUrl: "http://creative.test", now: () => clock });
  const verifyDeps = async () => {
    const { buildAuth } = await import("@/lib/auth/instance");
    return {
      provision: await provision(),
      auth: (org: Org) => buildAuth(org, { config: { rootDomain: "creative.test", sessionKey: "k", publicScheme: "http" as const }, sendMail: async () => {} }),
      now: () => clock,
    };
  };
  const tokenOf = (m: Mail) => /token=([A-Za-z0-9_-]+)/.exec(m.text)![1]!;
  const rowOf = async (s: string) => (await control.select().from(controlSchema.orgs).where(eq(controlSchema.orgs.slug, s)))[0];
  const input = { name: "Signup Studio", slug, email: "Owner@Example.org", password: "a long sign-up password", adminName: "Owner" };

  beforeAll(async () => {
    await admin(async (c) => {
      await c.query(`CREATE DATABASE ${c.escapeIdentifier(controlName)}`);
      await c.query(`CREATE ROLE ${c.escapeIdentifier(provRole)} LOGIN CREATEDB CREATEROLE PASSWORD ${c.escapeLiteral(provPassword)}`);
    });
    controlPool = new Pool({ connectionString: urlOf(controlName), max: 2 });
    control = drizzle(controlPool, { schema: controlSchema });
    await migrate(control, { migrationsFolder: "drizzle-control" });
    const { orgNames } = await import("@/lib/tenant/provision");
    made.dbs.push(orgNames(slug).database);
    made.roles.push(orgNames(slug).role);
  }, 120_000);

  afterAll(async () => {
    const { orgPools } = await import("@/db/pools");
    await orgPools().close();
    await controlPool?.end();
    await admin(async (c) => {
      for (const db of [...made.dbs, controlName]) await c.query(`DROP DATABASE IF EXISTS ${c.escapeIdentifier(db)} WITH (FORCE)`);
      for (const role of [...made.roles, provRole]) await c.query(`DROP ROLE IF EXISTS ${c.escapeIdentifier(role)}`).catch(() => undefined);
    });
  }, 60_000);

  it("holds the slug and mails a link, storing neither the password nor the token in the clear", async () => {
    const { startSignup } = await import("@/lib/platform/signup");
    expect(await startSignup(startDeps(), input, "203.0.113.1")).toEqual({ slug });
    const row = await rowOf(slug);
    expect(row).toMatchObject({ status: "pending_verification", name: "Signup Studio", provisioned: [] });
    expect(mails).toHaveLength(1);
    expect(mails[0]!.to).toBe("owner@example.org");
    expect(mails[0]!.text).toContain("http://creative.test/signup/verify?token=");
    const [held] = await control.select().from(controlSchema.orgSignups).where(eq(controlSchema.orgSignups.orgId, row!.id));
    expect(held!.passwordHash).not.toContain(input.password);
    expect(held!.tokenHash).not.toBe(tokenOf(mails[0]!));
  });

  it("refuses a slug taken by another sign-up, and a reserved one", async () => {
    const { startSignup, SignupError } = await import("@/lib/platform/signup");
    await expect(startSignup(startDeps(), { ...input, email: "other@example.org" }, "203.0.113.2")).rejects.toMatchObject({ status: 409, code: "slug_taken" });
    await expect(startSignup(startDeps(), { ...input, slug: "platform" }, "203.0.113.2")).rejects.toBeInstanceOf(SignupError);
    expect(await rowOf("platform")).toBeUndefined();
  });

  it("limits sign-ups per client address and per email address", async () => {
    const { startSignup, SIGNUP_LIMITS } = await import("@/lib/platform/signup");
    const ip = "198.51.100.7";
    for (let i = 0; i < SIGNUP_LIMITS.perIp.max; i++)
      await startSignup(startDeps(), { ...input, slug: `rl-${run}-${i}`, email: `p${i}@example.org` }, ip).catch((e) => expect(e.code).not.toBe("rate_limited"));
    await expect(startSignup(startDeps(), { ...input, slug: `rl-${run}-x`, email: "px@example.org" }, ip)).rejects.toMatchObject({ status: 429, code: "rate_limited" });
    const email = "many@example.org";
    for (let i = 0; i < SIGNUP_LIMITS.perEmail.max; i++) await startSignup(startDeps(), { ...input, slug: `rm-${run}-${i}`, email }, `192.0.2.${i}`);
    await expect(startSignup(startDeps(), { ...input, slug: `rm-${run}-x`, email }, "192.0.2.99")).rejects.toMatchObject({ status: 429 });
    // The window passes, and the address may sign up again.
    clock += SIGNUP_LIMITS.perEmail.windowMs + 1;
    await expect(startSignup(startDeps(), { ...input, slug: `rm-${run}-y`, email }, "192.0.2.100")).resolves.toEqual({ slug: `rm-${run}-y` });
  });

  it("refuses an unknown link, and provisions nothing", async () => {
    const { verifySignup } = await import("@/lib/platform/signup");
    await expect(verifySignup(await verifyDeps(), "no-such-token")).rejects.toMatchObject({ status: 404 });
    expect((await rowOf(slug))!.provisioned).toEqual([]);
  });

  it("verifies the address: provisions the organization, makes the person its admin, and leaves it pending approval", async () => {
    const { verifySignup } = await import("@/lib/platform/signup");
    const token = tokenOf(mails[0]!);
    expect(await verifySignup(await verifyDeps(), token)).toEqual({ slug, name: "Signup Studio" });
    const row = await rowOf(slug);
    expect(row!.status).toBe("pending_approval");
    expect(row!.provisioned).toEqual(expect.arrayContaining(["data-key", "database", "migrations"]));
    expect(await control.select().from(controlSchema.orgSignups).where(eq(controlSchema.orgSignups.orgId, row!.id))).toEqual([]);

    const { pgDirectory } = await import("@/lib/tenant/directory");
    const org = (await pgDirectory(control, master).bySlug(slug))!;
    const db = drizzle(new Pool({ connectionString: org.databaseUrl!, max: 1 }), { schema });
    try {
      const people = await db.select().from(schema.members);
      expect(people).toHaveLength(1);
      expect(people[0]).toMatchObject({ email: "owner@example.org", displayName: "Owner", workspaceRole: "admin", status: "active" });
      const [user] = await db.select().from(schema.authUsers).where(eq(schema.authUsers.email, "owner@example.org"));
      expect(user!.emailVerified).toBe(true);
      const accounts = await db.select().from(schema.authAccounts).where(eq(schema.authAccounts.userId, user!.id));
      const { verifyPassword } = await import("better-auth/crypto");
      expect(await verifyPassword({ hash: accounts[0]!.password!, password: input.password })).toBe(true);
    } finally {
      await db.$client.end();
    }

    // The link is spent; the subdomain serves the organization, its AI closed.
    await expect(verifySignup(await verifyDeps(), token)).rejects.toMatchObject({ status: 404 });
    const { routeRequest } = await import("@/lib/tenant/host");
    const statusOf = async () => (await rowOf(slug))!.status;
    expect(await routeRequest(`${slug}.creative.test`, "/sign-in", "creative.test", statusOf)).toEqual({ action: "org", slug });
    const { aiOpen } = await import("@/lib/tenant/approval");
    expect(aiOpen(org)).toBe(false);
  }, 120_000);

  it("refuses an expired link, and frees its slug for a new sign-up", async () => {
    const { startSignup, verifySignup, SIGNUP_HOURS } = await import("@/lib/platform/signup");
    const late = `late-${run}`;
    const before = mails.length;
    await startSignup(startDeps(), { ...input, slug: late, email: "late@example.org" }, "192.0.2.200");
    const token = tokenOf(mails[before]!);
    clock += SIGNUP_HOURS * 3_600_000 + 1;
    await expect(verifySignup(await verifyDeps(), token)).rejects.toMatchObject({ status: 410 });
    await startSignup(startDeps(), { ...input, name: "Late Again", slug: late, email: "late2@example.org" }, "192.0.2.201");
    expect((await rowOf(late))!.name).toBe("Late Again");
  });
});
