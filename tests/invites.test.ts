import { randomBytes } from "node:crypto";
import { and, eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Client, Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import * as schema from "@/db/schema";
import type { Mail } from "@/lib/mail";
import type { Org } from "@/lib/tenant/context";

// Invitations by email (plan criterion a6): an admin invites with a workspace role and, if they like, a brand space with
// its role; the link goes to the organization's own subdomain, works once and for seven days, and means nothing on
// another organization's subdomain; the person sets a password, or goes through SSO when the organization requires it;
// an admin revokes an invitation not yet accepted; each of these writes one audit row. Needs TEST_DATABASE_URL (a role
// that may create databases).

const PG = process.env.TEST_DATABASE_URL;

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

describe.skipIf(!PG)("invitations on PostgreSQL (TEST_DATABASE_URL)", () => {
  const run = randomBytes(3).toString("hex");
  const names = { a: `cw_test_inv_a_${run}`, b: `cw_test_inv_b_${run}` };
  const urlOf = (name: string) => {
    const u = new URL(PG!);
    u.pathname = `/${name}`;
    return u.toString();
  };
  const orgOf = (key: "a" | "b"): Org => ({
    id: `org-inv-${key}-${run}`,
    slug: `inv-${key}-${run}`,
    name: key === "a" ? "Acme" : "Globex",
    status: "active",
    databaseUrl: urlOf(names[key]),
    bucket: `media-${key}`,
    hubApp: `cw-inv-${key}`,
    hubProject: null,
    dataKey: randomBytes(32),
    hubAppSecret: null,
  });
  const A = orgOf("a");
  const B = orgOf("b");
  const SESSION_KEY = "k";
  const mails: Mail[] = [];
  const pools: Pool[] = [];
  type Db = ReturnType<typeof drizzle<typeof schema>>;
  let dbA: Db;
  let dbB: Db;
  type Auth = import("@/lib/auth/instance").Auth;
  let authA: Auth;
  const base = (o: Org) => `http://${o.slug}.creative.test`;
  const admin = { login: "an-admin_cw", name: "An Admin" };
  const deps = (o: Org, now?: () => number) => ({ sessionKey: SESSION_KEY, baseUrl: base(o), sendMail: async (m: Mail) => void mails.push(m), ...(now ? { now } : {}) });
  const tokenOf = (url: string) => url.split("/invite/")[1]!;
  const audits = async (db: Db, action: string) => db.select().from(schema.auditLog).where(eq(schema.auditLog.action, action));

  const pg = async (fn: (c: Client) => Promise<unknown>) => {
    const c = new Client({ connectionString: PG });
    await c.connect();
    try {
      await fn(c);
    } finally {
      await c.end();
    }
  };

  const passwordSignIn = async (email: string, password: string) => {
    const res = await authA.handler(
      new Request(`${base(A)}/api/auth/sign-in/email`, {
        method: "POST",
        headers: { origin: base(A), "content-type": "application/json", "x-forwarded-for": `10.9.${Math.floor(Math.random() * 250)}.1` },
        body: JSON.stringify({ email, password }),
      }),
    );
    return { status: res.status, cookie: res.headers.getSetCookie().join("; "), json: (await res.json().catch(() => ({}))) as Record<string, unknown> };
  };

  beforeAll(async () => {
    await pg(async (c) => {
      for (const n of Object.values(names)) await c.query(`CREATE DATABASE ${c.escapeIdentifier(n)}`);
    });
    for (const n of Object.values(names)) {
      const pool = new Pool({ connectionString: urlOf(n), max: 2 });
      pools.push(pool);
      await migrate(drizzle(pool, { schema }), { migrationsFolder: "drizzle" });
    }
    dbA = drizzle(pools[0]!, { schema });
    dbB = drizzle(pools[1]!, { schema });
    await dbA.insert(schema.spaces).values({ slug: "lumen", name: "Lumen" });
    const { buildAuth } = await import("@/lib/auth/instance");
    authA = buildAuth(A, { config: { rootDomain: "creative.test", sessionKey: SESSION_KEY, publicScheme: "http" }, sendMail: async (m) => void mails.push(m) });
  }, 120_000);

  afterAll(async () => {
    for (const p of pools) await p.end();
    const { orgPools } = await import("@/db/pools");
    await orgPools().close();
    await pg(async (c) => {
      for (const n of Object.values(names)) await c.query(`DROP DATABASE IF EXISTS ${c.escapeIdentifier(n)} WITH (FORCE)`);
    });
  }, 60_000);

  it("mails a link to the organization's subdomain, holds the member with the role and the space role, and audits once", async () => {
    const { createInvite, listInvites, INVITE_DAYS } = await import("@/lib/auth/invites");
    const made = await createInvite(dbA as never, A, deps(A), admin, { email: "Mai@Acme.test", name: "Mai Tran", role: "author", space: "lumen", spaceRole: "team_lead" });
    expect(made.url.startsWith(`${base(A)}/invite/`)).toBe(true);
    expect(made.expiresAt.getTime() - Date.now()).toBeGreaterThan((INVITE_DAYS * 24 - 1) * 3600_000);
    expect(made.expiresAt.getTime() - Date.now()).toBeLessThanOrEqual(INVITE_DAYS * 24 * 3600_000);
    const mail = mails.at(-1)!;
    expect(mail.to).toBe("mai@acme.test");
    expect(mail.subject).toBe("Bạn được mời vào Acme / You are invited to Acme");
    expect(mail.text).toContain(made.url);
    const [m] = await dbA.select().from(schema.members).where(eq(schema.members.email, "mai@acme.test"));
    expect(m).toMatchObject({ status: "invited", source: "invite", workspaceRole: "author", displayName: "Mai Tran" });
    const [space] = await dbA.select().from(schema.spaces).where(eq(schema.spaces.slug, "lumen"));
    const [sm] = await dbA.select().from(schema.spaceMembers).where(and(eq(schema.spaceMembers.memberId, m!.id), eq(schema.spaceMembers.spaceId, space!.id)));
    expect(sm?.role).toBe("team_lead");
    // Only the token's HMAC is stored.
    const [row] = await dbA.select().from(schema.invites).where(eq(schema.invites.id, made.id));
    expect(row!.tokenHash).not.toContain(tokenOf(made.url));
    expect((await audits(dbA, "user.invite")).filter((r) => r.target.startsWith("mai@acme.test"))).toHaveLength(1);
    expect((await listInvites(dbA as never)).find((i) => i.id === made.id)).toMatchObject({ status: "open", role: "author", space: "lumen", spaceRole: "team_lead" });
    await expect(createInvite(dbA as never, A, deps(A), admin, { email: "mai@acme.test", role: "reader" })).rejects.toMatchObject({ status: 409 });
  });

  it("is accepted once with a password, on its own organization's subdomain alone", async () => {
    const { createInvite, acceptInvite, invitePage, listInvites } = await import("@/lib/auth/invites");
    const made = await createInvite(dbA as never, A, deps(A), admin, { email: "lan@acme.test", role: "reader" });
    const token = tokenOf(made.url);
    // Another organization's subdomain: its own database and key find nothing.
    await expect(invitePage(dbB as never, B, SESSION_KEY, token)).rejects.toMatchObject({ status: 404 });
    await expect(invitePage(dbA as never, { ...A, dataKey: B.dataKey }, SESSION_KEY, token)).rejects.toMatchObject({ status: 404 });
    expect(await invitePage(dbA as never, A, SESSION_KEY, token)).toMatchObject({ email: "lan@acme.test", role: "reader", sso: false, org: "Acme" });
    const done = await acceptInvite(dbA as never, A, authA, SESSION_KEY, token, { name: "Lan Pham", password: "lan password 1" });
    expect(done.email).toBe("lan@acme.test");
    const [m] = await dbA.select().from(schema.members).where(eq(schema.members.email, "lan@acme.test"));
    expect(m).toMatchObject({ status: "active", workspaceRole: "reader", displayName: "Lan Pham", authUserId: done.userId });
    // The address is verified by the link: the password signs in at once.
    const signed = await passwordSignIn("lan@acme.test", "lan password 1");
    expect(signed.status).toBe(200);
    expect(signed.cookie).toContain("cw.session_token=");
    // Single use.
    await expect(acceptInvite(dbA as never, A, authA, SESSION_KEY, token, { password: "other password 2" })).rejects.toMatchObject({ status: 404 });
    await expect(invitePage(dbA as never, A, SESSION_KEY, token)).rejects.toMatchObject({ status: 404 });
    expect((await listInvites(dbA as never)).find((i) => i.id === made.id)?.status).toBe("accepted");
    expect((await audits(dbA, "user.accept")).filter((r) => r.target.startsWith("lan@acme.test"))).toHaveLength(1);
  });

  it("expires after seven days", async () => {
    const { createInvite, acceptInvite, listInvites } = await import("@/lib/auth/invites");
    const eightDaysAgo = Date.now() - 8 * 86_400_000;
    const made = await createInvite(dbA as never, A, deps(A, () => eightDaysAgo), admin, { email: "old@acme.test", role: "author" });
    await expect(acceptInvite(dbA as never, A, authA, SESSION_KEY, tokenOf(made.url), { password: "old password 1" })).rejects.toMatchObject({ status: 404 });
    // Six days and 23 hours after it was sent, it still works.
    const fresh = await createInvite(dbA as never, A, deps(A), admin, { email: "fresh@acme.test", role: "author" });
    const later = Date.now() + 6 * 86_400_000 + 23 * 3600_000;
    await expect(acceptInvite(dbA as never, A, authA, SESSION_KEY, tokenOf(fresh.url), { password: "fresh password 1" }, later)).resolves.toMatchObject({ email: "fresh@acme.test" });
    expect((await listInvites(dbA as never)).find((i) => i.id === made.id)?.status).toBe("expired");
    // An expired invitation does not block a new one to the same address.
    await expect(createInvite(dbA as never, A, deps(A), admin, { email: "old@acme.test", role: "author" })).resolves.toBeTruthy();
  });

  it("is revoked by an admin before it is accepted, and the held member goes", async () => {
    const { createInvite, acceptInvite, revokeInvite, listInvites } = await import("@/lib/auth/invites");
    const made = await createInvite(dbA as never, A, deps(A), admin, { email: "gone@acme.test", role: "author", space: "lumen", spaceRole: "member" });
    await revokeInvite(dbA as never, admin, made.id);
    expect(await dbA.select().from(schema.members).where(eq(schema.members.email, "gone@acme.test"))).toHaveLength(0);
    await expect(acceptInvite(dbA as never, A, authA, SESSION_KEY, tokenOf(made.url), { password: "gone password 1" })).rejects.toMatchObject({ status: 404 });
    await expect(revokeInvite(dbA as never, admin, made.id)).rejects.toMatchObject({ status: 409 });
    expect((await listInvites(dbA as never)).find((i) => i.id === made.id)?.status).toBe("revoked");
    expect((await audits(dbA, "invite.revoke")).filter((r) => r.target.startsWith("gone@acme.test"))).toHaveLength(1);
    // An accepted invitation cannot be revoked.
    const lan = (await listInvites(dbA as never)).find((i) => i.email === "lan@acme.test")!;
    await expect(revokeInvite(dbA as never, admin, lan.id)).rejects.toMatchObject({ status: 409 });
  });

  it("sends a member through SSO when the organization requires it, and lets an admin set a password", async () => {
    const { createInvite, acceptInvite, invitePage } = await import("@/lib/auth/invites");
    await dbA.insert(schema.authPolicy).values({ id: 1, ssoRequired: true }).onConflictDoUpdate({ target: schema.authPolicy.id, set: { ssoRequired: true } });
    try {
      const member = await createInvite(dbA as never, A, deps(A), admin, { email: "sso@acme.test", role: "author" });
      expect(await invitePage(dbA as never, A, SESSION_KEY, tokenOf(member.url))).toMatchObject({ sso: true });
      await expect(acceptInvite(dbA as never, A, authA, SESSION_KEY, tokenOf(member.url), { password: "sso password 1" })).rejects.toMatchObject({ status: 409 });
      // Still open: the person takes it through SSO.
      expect(await invitePage(dbA as never, A, SESSION_KEY, tokenOf(member.url))).toMatchObject({ email: "sso@acme.test" });
      const boss = await createInvite(dbA as never, A, deps(A), admin, { email: "boss@acme.test", role: "admin" });
      expect(await invitePage(dbA as never, A, SESSION_KEY, tokenOf(boss.url))).toMatchObject({ sso: false });
      await expect(acceptInvite(dbA as never, A, authA, SESSION_KEY, tokenOf(boss.url), { password: "boss password 1" })).resolves.toMatchObject({ email: "boss@acme.test" });
    } finally {
      await dbA.update(schema.authPolicy).set({ ssoRequired: false }).where(eq(schema.authPolicy.id, 1));
    }
  });

  it("refuses an invitation to a member, a bad address, and a space without a role", async () => {
    const { createInvite } = await import("@/lib/auth/invites");
    await expect(createInvite(dbA as never, A, deps(A), admin, { email: "lan@acme.test", role: "author" })).rejects.toMatchObject({ status: 409 });
    await expect(createInvite(dbA as never, A, deps(A), admin, { email: "not-an-address", role: "author" })).rejects.toMatchObject({ status: 400 });
    await expect(createInvite(dbA as never, A, deps(A), admin, { email: "x@acme.test", role: "author", space: "lumen" })).rejects.toMatchObject({ status: 400 });
    await expect(createInvite(dbA as never, A, deps(A), admin, { email: "x@acme.test", role: "author", space: "nope", spaceRole: "member" })).rejects.toMatchObject({ status: 404 });
  });
});
