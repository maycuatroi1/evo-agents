import { randomBytes } from "node:crypto";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Client, Pool } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import * as schema from "@/db/schema";
import { checkTenant, type Tenancy } from "@/lib/bff";
import { verify } from "@/lib/hmac";
import type { Org } from "@/lib/tenant/context";

// The hub knows no organizations: each organization's people reach it through the organization's own hub app, under a
// subject fixed on their member row, and the BFF keeps their calls to the organization's projects and members. The
// pure half always runs; the half on PostgreSQL needs TEST_DATABASE_URL (a role that may create databases).

const PG = process.env.TEST_DATABASE_URL;

const state = vi.hoisted(() => ({
  db: undefined as unknown,
  org: undefined as unknown,
  session: null as unknown,
  resolved: null as unknown,
  hubCalls: [] as { path: string; init: RequestInit }[],
}));

vi.mock("next/headers", () => ({
  headers: () => {
    throw new Error("`headers` was called outside a request scope.");
  },
  cookies: () => {
    throw new Error("`cookies` was called outside a request scope.");
  },
}));
vi.mock("@/lib/config", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/config")>();
  return { ...real, config: () => ({ rootDomain: "creative.test", sessionKey: "k", hubUrl: "https://hub.test" }) };
});
vi.mock("@/db/client", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/db/client")>()), db: () => state.db }));
vi.mock("@/lib/tenant/request", () => ({ currentOrg: async () => state.org, currentOrgSlug: async () => (state.org as Org | undefined)?.slug ?? null }));
vi.mock("@/lib/session", () => ({ currentSession: async () => state.session, resolveSession: async () => state.resolved }));
vi.mock("@/lib/hub", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/hub")>();
  return {
    ...real,
    hubFetch: async (_url: string, _token: string, path: string, init: RequestInit) => {
      state.hubCalls.push({ path, init });
      return Response.json({ ok: true });
    },
  };
});

const tenancy = (projects: string[], members: string[]): Tenancy => ({
  projects: new Set(projects),
  members: async (logins) => new Set(logins.filter((l) => members.includes(l))),
});

describe("the BFF's organization bounds", () => {
  const t = tenancy(["acme", "acme-spring"], ["mai_cw-acme", "lan_cw-acme"]);

  it("refuses a hub route naming a project the organization does not own", async () => {
    expect(await checkTenant("GET", "/v1/projects/globex/runs", null, t)).toMatchObject({ ok: false, status: 403 });
    expect(await checkTenant("POST", "/v1/projects/globex/task-runs", {}, t)).toMatchObject({ ok: false, status: 403 });
    expect(await checkTenant("POST", "/v1/kg/globex/tools/kg_search", {}, t)).toMatchObject({ ok: false, status: 403 });
    expect(await checkTenant("GET", "/v1/projects/globex/curator/history?q=acme", null, t)).toMatchObject({ ok: false, status: 403 });
    expect(await checkTenant("POST", "/v1/chats", { project: "globex" }, t)).toMatchObject({ ok: false, status: 403 });
  });

  it("refuses adding to a chat anyone who is not a member of the organization", async () => {
    expect(await checkTenant("PUT", "/v1/chats/7/people/ceo_cw-globex", null, t)).toMatchObject({ ok: false, status: 403 });
    expect(await checkTenant("PUT", "/v1/chats/7/people/ceo_cw-globex?x=1", null, t)).toMatchObject({ ok: false, status: 403 });
    expect(await checkTenant("POST", "/v1/chats", { people: ["mai_cw-acme", "ceo_cw-globex"] }, t)).toMatchObject({ ok: false, status: 403 });
    expect(await checkTenant("POST", "/v1/chats", { people: [1] }, t)).toMatchObject({ ok: false, status: 400 });
  });

  it("passes what stays inside the organization", async () => {
    expect(await checkTenant("GET", "/v1/projects/acme/runs/9/events?after=1", null, t)).toBeNull();
    expect(await checkTenant("POST", "/v1/kg/acme-spring/tools/kg_search", { query: "x" }, t)).toBeNull();
    expect(await checkTenant("PUT", "/v1/chats/7/people/lan_cw-acme", null, t)).toBeNull();
    expect(await checkTenant("POST", "/v1/chats", { people: ["mai_cw-acme"], project: "acme" }, t)).toBeNull();
    expect(await checkTenant("GET", "/v1/chats/7/messages", null, t)).toBeNull();
    // Removing a person is not adding one.
    expect(await checkTenant("DELETE", "/v1/chats/7/people/ceo_cw-globex", null, t)).toBeNull();
  });
});

describe.skipIf(!PG)("an organization's hub identity on PostgreSQL (TEST_DATABASE_URL)", () => {
  const run = randomBytes(3).toString("hex");
  const names = { a: `cw_test_hub_a_${run}`, b: `cw_test_hub_b_${run}` };
  const urlOf = (name: string) => {
    const u = new URL(PG!);
    u.pathname = `/${name}`;
    return u.toString();
  };
  const orgOf = (key: "a" | "b"): Org => ({
    id: `org-${key}-${run}`,
    slug: `hub-${key}-${run}`,
    name: key === "a" ? "Acme" : "Globex",
    status: "active",
    databaseUrl: urlOf(names[key]),
    bucket: `media-${key}`,
    hubApp: `cw-hub-${key}`,
    hubProject: key === "a" ? "acme" : "globex",
    dataKey: randomBytes(32),
    hubAppSecret: `evk_secret_${key}_${run}`,
  });
  const A = orgOf("a");
  const B = orgOf("b");
  const pools: Pool[] = [];
  let dbA: ReturnType<typeof drizzle<typeof schema>>;
  let dbB: ReturnType<typeof drizzle<typeof schema>>;
  type Auth = import("@/lib/auth/instance").Auth;
  let authA: Auth;

  /** The hub's app-session exchange: a member is (app, subject), their login fixed at the first exchange; every
   * session says admin, which the app must not believe. */
  const exchanges: { app: string; subject: string; login: string; signed: boolean }[] = [];
  const hubLogins = new Map<string, string>();
  let tokenN = 0;
  const hubFetchStub = (async (_url: string, init: RequestInit) => {
    const body = String(init.body);
    const h = init.headers as Record<string, string>;
    const parsed = JSON.parse(body) as { app: string; subject: string; login: string };
    const secret = parsed.app === A.hubApp ? A.hubAppSecret! : B.hubAppSecret!;
    const signed = verify(secret, h["X-Evo-App-Timestamp"]!, body, h["X-Evo-App-Signature"]!);
    exchanges.push({ ...parsed, signed });
    if (!signed) return new Response("bad signature", { status: 401 });
    const key = `${parsed.app}\n${parsed.subject}`;
    if (!hubLogins.has(key)) hubLogins.set(key, `${parsed.login}_${parsed.app}`);
    return Response.json({ token: `eva_tok_${++tokenN}_${run}`, token_id: tokenN, login: hubLogins.get(key), admin: true, expires_at: new Date(Date.now() + 3_600_000).toISOString() });
  }) as unknown as typeof fetch;
  const hub = { hubUrl: "https://hub.test", sessionKey: "k", fetch: hubFetchStub };

  const admin = async (fn: (c: Client) => Promise<unknown>) => {
    const c = new Client({ connectionString: PG });
    await c.connect();
    try {
      await fn(c);
    } finally {
      await c.end();
    }
  };

  /** A sign-in session of the account, as Better Auth's getSession gives it. */
  const signedIn = async (userId: string, twoFactorEnabled = false) => {
    const ctx = await authA.$context;
    const s = await ctx.internalAdapter.createSession(userId);
    return { session: { id: s.id, expiresAt: s.expiresAt }, user: { id: userId, twoFactorEnabled } };
  };

  beforeAll(async () => {
    await admin(async (c) => {
      for (const n of Object.values(names)) await c.query(`CREATE DATABASE ${c.escapeIdentifier(n)}`);
    });
    for (const n of Object.values(names)) {
      const pool = new Pool({ connectionString: urlOf(n), max: 2 });
      pools.push(pool);
      await migrate(drizzle(pool, { schema }), { migrationsFolder: "drizzle" });
    }
    dbA = drizzle(pools[0]!, { schema });
    dbB = drizzle(pools[1]!, { schema });
    const { buildAuth } = await import("@/lib/auth/instance");
    authA = buildAuth(A, { config: { rootDomain: "creative.test", sessionKey: "k", publicScheme: "http" }, sendMail: async () => {} });
  }, 120_000);

  afterAll(async () => {
    for (const p of pools) await p.end();
    const { orgPools } = await import("@/db/pools");
    await orgPools().close();
    await admin(async (c) => {
      for (const n of Object.values(names)) await c.query(`DROP DATABASE IF EXISTS ${c.escapeIdentifier(n)} WITH (FORCE)`);
    });
  }, 60_000);

  beforeEach(() => {
    exchanges.length = 0;
  });

  it("exchanges with the organization's own hub app and secret, and fixes the member's subject", async () => {
    const { createPasswordMember } = await import("@/lib/auth/accounts");
    const { resolveSignIn } = await import("@/lib/auth/resolve");
    const made = await createPasswordMember(dbA as never, A, authA, { email: "mai@acme.test", name: "Mai", password: "mai password 1", role: "author", emailVerified: true });
    const r = await resolveSignIn(dbA as never, A, await signedIn(made.userId), hub);
    expect(r).toMatchObject({ kind: "ok", session: { org: A.slug, login: `mai_${A.hubApp}`, admin: false } });
    expect(exchanges).toEqual([{ app: A.hubApp, subject: `cw:${made.userId}`, login: "mai", signed: true }]);
    const [m] = await dbA.select().from(schema.members).where(eq(schema.members.id, made.memberId));
    expect(m?.hubSubject).toBe(`cw:${made.userId}`);
  });

  it("gives the same hub login to a password sign-in and an SSO sign-in of the same person", async () => {
    const { createPasswordMember, memberForSso, accountForSso } = await import("@/lib/auth/accounts");
    const { resolveSignIn } = await import("@/lib/auth/resolve");
    const made = await createPasswordMember(dbA as never, A, authA, { email: "lan@acme.test", name: "Lan", password: "lan password 1", role: "author", emailVerified: true });
    const byPassword = await resolveSignIn(dbA as never, A, await signedIn(made.userId), hub);
    const again = await resolveSignIn(dbA as never, A, await signedIn(made.userId), hub);
    // The IdP's subject and handle differ from the password account's: the member's row keeps the subject fixed first.
    const who = { subject: "oidc|lan-42", login: "Lan-Nguyen", name: "Lan Nguyen" };
    const member = await memberForSso(dbA as never, A, who, { email: "Lan@Acme.test", groups: [] });
    expect(member.id).toBe(made.memberId);
    expect(member.hubSubject).toBe(`cw:${made.userId}`);
    const userId = await accountForSso(dbA as never, authA, member, who, { email: "lan@acme.test", groups: [] });
    expect(userId).toBe(made.userId);
    const bySso = await resolveSignIn(dbA as never, A, await signedIn(userId), hub);
    expect(byPassword).toMatchObject({ kind: "ok", session: { login: `lan_${A.hubApp}` } });
    expect(again).toMatchObject({ kind: "ok", session: { login: `lan_${A.hubApp}` } });
    expect(bySso).toMatchObject({ kind: "ok", session: { login: `lan_${A.hubApp}` } });
    expect(new Set(exchanges.map((e) => e.subject))).toEqual(new Set([`cw:${made.userId}`]));
    expect(exchanges.every((e) => e.app === A.hubApp && e.signed)).toBe(true);

    // An SSO-first member gets the IdP's subject, and the same login at every sign-in after.
    const first = await memberForSso(dbA as never, A, { subject: "oidc|binh-7", login: "binh" }, { email: "binh@acme.test", groups: [] });
    expect(first.hubSubject).toBe("oidc|binh-7");
    const binhUser = await accountForSso(dbA as never, authA, first, { subject: "oidc|binh-7", login: "binh" }, { email: "binh@acme.test", groups: [] });
    const s1 = await resolveSignIn(dbA as never, A, await signedIn(binhUser), hub);
    const later = await memberForSso(dbA as never, A, { subject: "oidc|binh-7", login: "binh-renamed" }, { email: "binh.new@acme.test", groups: [] });
    expect(later.id).toBe(first.id);
    const s2 = await resolveSignIn(dbA as never, A, await signedIn(binhUser), hub);
    expect(s1).toMatchObject({ kind: "ok", session: { login: `binh_${A.hubApp}` } });
    expect(s2).toMatchObject({ kind: "ok", session: { login: `binh_${A.hubApp}` } });
  });

  it("takes Session.admin from the organization's role alone, never from the hub's admin flag", async () => {
    const { createPasswordMember } = await import("@/lib/auth/accounts");
    const { resolveSignIn } = await import("@/lib/auth/resolve");
    const author = await createPasswordMember(dbA as never, A, authA, { email: "tuan@acme.test", name: "Tuan", password: "tuan password 1", role: "author", emailVerified: true });
    const boss = await createPasswordMember(dbA as never, A, authA, { email: "chi@acme.test", name: "Chi", password: "chi password 1", role: "admin", emailVerified: true });
    expect(await resolveSignIn(dbA as never, A, await signedIn(author.userId), hub)).toMatchObject({ kind: "ok", session: { admin: false } });
    expect(await resolveSignIn(dbA as never, A, await signedIn(boss.userId), hub)).toMatchObject({ kind: "ok", session: { admin: true } });
    // Without a hub session (no app secret yet), the role still decides, and the token is empty.
    const pending = { ...A, hubAppSecret: null };
    expect(await resolveSignIn(dbA as never, pending, await signedIn(boss.userId), hub)).toMatchObject({ kind: "ok", session: { admin: true, token: "" } });
    // A deactivated member has no session at all.
    await dbA.update(schema.members).set({ status: "deactivated" }).where(eq(schema.members.id, author.memberId));
    expect(await resolveSignIn(dbA as never, A, await signedIn(author.userId), hub)).toBeNull();
  });

  it("keeps the hub token sealed in the organization's database, and out of every response", async () => {
    const { createPasswordMember } = await import("@/lib/auth/accounts");
    const { resolveSignIn } = await import("@/lib/auth/resolve");
    const made = await createPasswordMember(dbA as never, A, authA, { email: "hoa@acme.test", name: "Hoa", password: "hoa password 1", role: "author", emailVerified: true });
    const si = await signedIn(made.userId);
    const r = await resolveSignIn(dbA as never, A, si, hub);
    if (r?.kind !== "ok") throw new Error("no session");
    expect(r.session.token).toMatch(/^eva_tok_/);
    const [row] = await dbA.select().from(schema.hubSessions).where(eq(schema.hubSessions.authSessionId, si.session.id));
    expect(row?.sealed).toBeTruthy();
    expect(row?.sealed).not.toContain(r.session.token);
    // The stored session is reused while it lasts: no second exchange.
    const n = exchanges.length;
    const again = await resolveSignIn(dbA as never, A, si, hub);
    expect(again).toMatchObject({ kind: "ok", session: { token: r.session.token } });
    expect(exchanges.length).toBe(n);
    // Another organization's key cannot open it.
    const { openSecret } = await import("@/lib/tenant/keys");
    const { orgSubkey } = await import("@/lib/auth/keys");
    expect(() => openSecret(orgSubkey(B, "k", "hub-session"), `hub-session:${si.session.id}`, row!.sealed)).toThrow();

    // /api/auth/me shows who is signed in, never the token.
    state.resolved = r;
    const me = await import("@/app/api/auth/me/route");
    const res = await me.GET();
    const text = await res.text();
    expect(text).toContain(r.session.login);
    expect(text).not.toContain(r.session.token);
  });

  it("refuses through the BFF a chat invite of a non-member and a project of another organization", async () => {
    await dbA.insert(schema.spaces).values({ slug: "spring", name: "Spring", hubProject: "acme-spring" });
    await dbB.insert(schema.members).values({ hubLogin: `ceo_${B.hubApp}`, displayName: "CEO", status: "active", source: "invite" });
    const route = await import("@/app/api/hub/[...path]/route");
    state.db = dbA;
    state.org = A;
    state.session = { org: A.slug, token: "eva_route", login: `mai_${A.hubApp}`, admin: false, expiresAt: "2030-01-01T00:00:00Z" };
    state.hubCalls.length = 0;
    const call = (method: string, path: string, body?: unknown) =>
      route[method as "PUT"](
        new Request(`http://${A.slug}.creative.test/api/hub/${path}`, {
          method,
          headers: { host: `${A.slug}.creative.test`, origin: `http://${A.slug}.creative.test`, "content-type": "application/json" },
          body: body === undefined ? undefined : JSON.stringify(body),
        }),
        { params: Promise.resolve({ path: path.split("/") }) },
      );
    expect((await call("PUT", `chats/7/people/ceo_${B.hubApp}`)).status).toBe(403);
    expect((await call("POST", "chats", { title: "x", people: [`ceo_${B.hubApp}`] })).status).toBe(403);
    expect((await call("POST", "projects/globex/task-runs", {})).status).toBe(403);
    expect((await call("GET", "projects/globex/runs")).status).toBe(403);
    expect((await call("POST", "kg/globex/tools/kg_search", { query: "plans" })).status).toBe(403);
    expect(state.hubCalls).toEqual([]);

    expect((await call("PUT", `chats/7/people/mai_${A.hubApp}`)).status).toBe(200);
    expect((await call("POST", "projects/acme-spring/task-runs", { prompt: "x" })).status).toBe(200);
    expect((await call("GET", "projects/acme/runs")).status).toBe(200);
    expect(state.hubCalls.map((c) => c.path)).toEqual([`/v1/chats/7/people/mai_${A.hubApp}`, "/v1/projects/acme-spring/task-runs", "/v1/projects/acme/runs"]);
    expect(state.hubCalls[1]!.init.body).toBe(JSON.stringify({ prompt: "x" }));
    // A deactivated member is no longer someone to add.
    await dbA.update(schema.members).set({ status: "deactivated" }).where(eq(schema.members.hubLogin, `mai_${A.hubApp}`));
    expect((await call("PUT", `chats/7/people/mai_${A.hubApp}`)).status).toBe(403);
  });
});
