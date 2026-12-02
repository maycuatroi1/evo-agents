import { createHmac, randomBytes } from "node:crypto";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Client, Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import * as schema from "@/db/schema";
import type { Mail } from "@/lib/mail";
import type { Org } from "@/lib/tenant/context";

// Sign-in by email and password on an organization's subdomain: verification, a forgotten and a changed password,
// TOTP with backup codes, the organization's "MFA required", the limits on failed sign-ins, and where it all lives (the
// organization's own database). The pure half (mail, Mailgun, keys) always runs; the half on PostgreSQL needs
// TEST_DATABASE_URL (a role that may create databases) and drives each organization's Better Auth instance over HTTP.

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

describe("sign-in mail", () => {
  it("speaks Vietnamese and English from the catalogs, and escapes the link in HTML", async () => {
    const { composeMail } = await import("@/lib/mail");
    const m = composeMail("verify", "mai@acme.test", { org: "Acme", name: "Mai", url: "https://acme.creative.test/api/auth/verify-email?token=a&b=<x>", hours: 24 });
    expect(m.subject).toBe("Xác minh email cho Acme / Verify your email for Acme");
    expect(m.text).toContain("Chào Mai");
    expect(m.text).toContain("Hello Mai");
    expect(m.text).toContain("https://acme.creative.test/api/auth/verify-email?token=a&b=<x>");
    expect(m.html).toContain("token=a&amp;b=&lt;x&gt;");
    expect(m.html).not.toContain("<x>");
    const r = composeMail("reset", "mai@acme.test", { org: "Acme", name: "Mai", url: "https://x.test/r", hours: 1 });
    expect(r.subject).toBe("Đặt lại mật khẩu trên Acme / Reset your password on Acme");
  });

  it("goes through Mailgun's API with the platform's key and sending domain", async () => {
    const { mailgun } = await import("@/lib/mail");
    let seen: { url: string; init: RequestInit } | undefined;
    const f = (async (url: string, init: RequestInit) => {
      seen = { url, init };
      return new Response("{}", { status: 200 });
    }) as unknown as typeof fetch;
    const send = mailgun({ apiKey: "key-test", domain: "mail.creative.test", apiUrl: "https://api.mailgun.test" }, "Acme", f);
    await send({ to: "mai@acme.test", subject: "S", text: "T", html: "<p>H</p>" });
    expect(seen?.url).toBe("https://api.mailgun.test/v3/mail.creative.test/messages");
    const headers = seen?.init.headers as Record<string, string>;
    expect(headers.Authorization).toBe(`Basic ${Buffer.from("api:key-test").toString("base64")}`);
    const form = new URLSearchParams(String(seen?.init.body));
    expect(Object.fromEntries(form)).toEqual({ from: "Acme <no-reply@mail.creative.test>", to: "mai@acme.test", subject: "S", text: "T", html: "<p>H</p>" });
    const refusing = mailgun({ apiKey: "k", domain: "d", apiUrl: "https://a" }, "A", (async () => new Response("no", { status: 401 })) as unknown as typeof fetch);
    await expect(refusing({ to: "a@b.c", subject: "", text: "", html: "" })).rejects.toThrow(/401/);
  });

  it("reads Mailgun from the platform's environment, and has no stand-in in production", async () => {
    const { loadConfig } = await import("@/lib/config");
    const { mailer } = await import("@/lib/mail");
    const base = { HUB_URL: "https://hub.test", SESSION_KEY: "k", WORKSPACE_ROOT_DOMAIN: "creative.test", CONTROL_DATABASE_URL: "postgres://x", S3_ACCESS_KEY_ID: "a", S3_SECRET_ACCESS_KEY: "s", WORKSPACE_SSO: "dev", NODE_ENV: "test" };
    expect(loadConfig(base).mail).toBeUndefined();
    expect(loadConfig({ ...base, MAILGUN_API_KEY: "k", MAILGUN_DOMAIN: "mail.x.test", MAILGUN_API_URL: "https://api.eu.mailgun.net/" }).mail).toEqual({
      apiKey: "k",
      domain: "mail.x.test",
      apiUrl: "https://api.eu.mailgun.net",
      from: undefined,
    });
    await expect(mailer(undefined, "A", { NODE_ENV: "production" })({ to: "a@b.c", subject: "", text: "", html: "" })).rejects.toThrow(/MAILGUN/);
  });
});

describe("each organization's sign-in", () => {
  it("is keyed by its own secret and served at its own subdomain", async () => {
    const { authSecret, orgBaseUrl } = await import("@/lib/auth/keys");
    const a = { id: "a", dataKey: randomBytes(32) };
    const b = { id: "b", dataKey: randomBytes(32) };
    expect(authSecret(a, "k")).not.toBe(authSecret(b, "k"));
    expect(authSecret(a, "k")).toHaveLength(64);
    expect(orgBaseUrl({ slug: "acme" }, { rootDomain: "creative.test", publicScheme: "https" })).toBe("https://acme.creative.test");
    expect(orgBaseUrl({ slug: "acme" }, { rootDomain: "localhost", publicScheme: "http", publicPort: "3000" })).toBe("http://acme.localhost:3000");
  });
});

/** A TOTP code (RFC 6238: SHA-1, 30 s, 6 digits) of a base32 secret. */
function totp(secret: string, at = Date.now()): string {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const c of secret.replace(/=+$/, "").toUpperCase()) bits += alphabet.indexOf(c).toString(2).padStart(5, "0");
  const key = Buffer.from(bits.match(/.{8}/g)!.map((b) => parseInt(b, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(at / 30_000)));
  const h = createHmac("sha1", key).update(counter).digest();
  const o = h[h.length - 1]! & 0xf;
  return String((h.readUInt32BE(o) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}

describe.skipIf(!PG)("email, password and MFA on PostgreSQL (TEST_DATABASE_URL)", () => {
  const run = randomBytes(3).toString("hex");
  const names = { a: `cw_test_auth_a_${run}`, b: `cw_test_auth_b_${run}` };
  const urlOf = (name: string) => {
    const u = new URL(PG!);
    u.pathname = `/${name}`;
    return u.toString();
  };
  const orgOf = (key: "a" | "b"): Org => ({
    id: `org-${key}-${run}`,
    slug: `auth-${key}-${run}`,
    name: key === "a" ? "Acme" : "Globex",
    status: "active",
    databaseUrl: urlOf(names[key]),
    bucket: `media-${key}`,
    hubApp: `cw-auth-${key}`,
    hubProject: null,
    dataKey: randomBytes(32),
    hubAppSecret: null,
  });
  const A = orgOf("a");
  const B = orgOf("b");
  const mails: Mail[] = [];
  const pools: Pool[] = [];
  let dbA: ReturnType<typeof drizzle<typeof schema>>;
  let dbB: ReturnType<typeof drizzle<typeof schema>>;
  type Auth = import("@/lib/auth/instance").Auth;
  let authA: Auth;
  let authB: Auth;
  const base = (o: Org) => `http://${o.slug}.creative.test`;

  const admin = async (fn: (c: Client) => Promise<unknown>) => {
    const c = new Client({ connectionString: PG });
    await c.connect();
    try {
      await fn(c);
    } finally {
      await c.end();
    }
  };

  /** A request to an organization's auth routes, from its own page, from client address `ip`. */
  const call = async (auth: Auth, o: Org, path: string, init: { body?: unknown; cookie?: string; ip?: string; method?: string } = {}) => {
    const headers = new Headers({ origin: base(o), "x-forwarded-for": init.ip ?? "10.0.0.1" });
    if (init.body !== undefined) headers.set("content-type", "application/json");
    if (init.cookie) headers.set("cookie", init.cookie);
    const res = await auth.handler(
      new Request(path.startsWith("http") ? path : `${base(o)}/api/auth${path}`, {
        method: init.method ?? (init.body === undefined ? "GET" : "POST"),
        headers,
        body: init.body === undefined ? undefined : JSON.stringify(init.body),
      }),
    );
    const cookie = res.headers
      .getSetCookie()
      .map((c) => c.split(";")[0]!)
      .filter((c) => !c.endsWith("="))
      .join("; ");
    const text = await res.text();
    let json: Record<string, unknown> = {};
    try {
      json = text ? (JSON.parse(text) as Record<string, unknown>) : {};
    } catch {
      json = {};
    }
    return { status: res.status, cookie, json, location: res.headers.get("location") };
  };
  const lastMail = (to: string) => [...mails].reverse().find((m) => m.to === to);
  const linkIn = (m: Mail | undefined) => /(https?:\/\/\S+)/.exec(m?.text ?? "")?.[1] ?? "";

  const member = async (auth: Auth, db: typeof dbA, o: Org, email: string, password: string, verified = true, role: "admin" | "author" = "author") => {
    const { createPasswordMember } = await import("@/lib/auth/accounts");
    return createPasswordMember(db as never, o, auth, { email, name: email.split("@")[0]!, password, role, emailVerified: verified });
  };
  const signIn = (auth: Auth, o: Org, email: string, password: string, ip = "10.0.0.1") => call(auth, o, "/sign-in/email", { body: { email, password }, ip });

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
    const deps = { config: { rootDomain: "creative.test", sessionKey: "k", publicScheme: "http" as const }, sendMail: async (m: Mail) => void mails.push(m) };
    authA = buildAuth(A, deps);
    authB = buildAuth(B, deps);
  }, 120_000);

  afterAll(async () => {
    for (const p of pools) await p.end();
    const { orgPools } = await import("@/db/pools");
    await orgPools().close();
    await admin(async (c) => {
      for (const n of Object.values(names)) await c.query(`DROP DATABASE IF EXISTS ${c.escapeIdentifier(n)} WITH (FORCE)`);
    });
  }, 60_000);

  it("verifies the address before the first sign-in, by a bilingual mail to the subdomain's link", async () => {
    await member(authA, dbA, A, "mai@acme.test", "correct horse 1", false);
    const first = await signIn(authA, A, "mai@acme.test", "correct horse 1", "10.1.0.1");
    expect(first.status).toBe(403);
    expect(first.cookie).not.toContain("session_token");
    const mail = lastMail("mai@acme.test");
    expect(mail?.subject).toContain("Xác minh email");
    expect(mail?.subject).toContain("Verify your email");
    const link = linkIn(mail);
    expect(link.startsWith(`${base(A)}/api/auth/verify-email?token=`)).toBe(true);
    const verified = await call(authA, A, link, { ip: "10.1.0.1" });
    expect([200, 302]).toContain(verified.status);
    const [u] = await dbA.select().from(schema.authUsers).where(eq(schema.authUsers.email, "mai@acme.test"));
    expect(u?.emailVerified).toBe(true);
    const again = await signIn(authA, A, "mai@acme.test", "correct horse 1", "10.1.0.2");
    expect(again.status).toBe(200);
    expect(again.cookie).toContain("cw.session_token=");
  });

  it("keeps the user and the password's hash in the organization's own database, and its session there alone", async () => {
    await member(authA, dbA, A, "lan@acme.test", "lan password 1");
    const [u] = await dbA.select().from(schema.authUsers).where(eq(schema.authUsers.email, "lan@acme.test"));
    const [acct] = await dbA.select().from(schema.authAccounts).where(eq(schema.authAccounts.userId, u!.id));
    expect(acct?.providerId).toBe("credential");
    expect(acct?.password).toBeTruthy();
    expect(acct?.password).not.toContain("lan password 1");
    expect(await dbB.select().from(schema.authUsers).where(eq(schema.authUsers.email, "lan@acme.test"))).toEqual([]);
    const [m] = await dbA.select().from(schema.members).where(eq(schema.members.authUserId, u!.id));
    expect(m?.hubLogin).toBe(`lan_${A.hubApp}`);
    // A's account does not exist on B's subdomain, and A's session cookie means nothing there.
    expect((await signIn(authB, B, "lan@acme.test", "lan password 1", "10.2.0.1")).status).toBe(401);
    const s = await signIn(authA, A, "lan@acme.test", "lan password 1", "10.2.0.2");
    expect(s.status).toBe(200);
    expect(await authA.api.getSession({ headers: new Headers({ cookie: s.cookie }) })).toMatchObject({ user: { email: "lan@acme.test" } });
    expect(await authB.api.getSession({ headers: new Headers({ cookie: s.cookie }) })).toBeNull();
    // Nobody signs themselves up on an organization's subdomain: people come by invitation or SSO.
    expect((await call(authA, A, "/sign-up/email", { body: { email: "x@x.test", password: "x password 1", name: "X" }, ip: "10.2.0.3" })).status).toBeGreaterThanOrEqual(400);
  });

  it("locks an address after five wrong passwords, whatever the client's address, and limits each client's attempts", async () => {
    await member(authA, dbA, A, "binh@acme.test", "binh password 1");
    for (let i = 0; i < 5; i++) expect((await signIn(authA, A, "binh@acme.test", "wrong password", `10.3.${i}.1`)).status).toBe(401);
    const locked = await signIn(authA, A, "binh@acme.test", "binh password 1", "10.3.9.1");
    expect(locked.status).toBe(429);
    expect(locked.cookie).not.toContain("session_token");
    // One client hammering the sign-in is refused by the rate limit, kept in the organization's database.
    const statuses: number[] = [];
    for (let i = 0; i < 12; i++) statuses.push((await signIn(authA, A, `nobody${i}@acme.test`, "wrong password", "10.4.0.1")).status);
    expect(statuses.slice(0, 10).every((s) => s === 401)).toBe(true);
    expect(statuses.slice(10)).toEqual([429, 429]);
    expect((await dbA.select().from(schema.authRateLimits)).length).toBeGreaterThan(0);
  });

  it("resets a forgotten password through a mailed link, and changes one with the current password", async () => {
    await member(authA, dbA, A, "hoa@acme.test", "hoa password 1");
    const asked = await call(authA, A, "/request-password-reset", { body: { email: "hoa@acme.test", redirectTo: "/reset-password" }, ip: "10.5.0.1" });
    expect(asked.status).toBe(200);
    const mail = lastMail("hoa@acme.test");
    expect(mail?.subject).toContain("Đặt lại mật khẩu");
    expect(mail?.subject).toContain("Reset your password");
    const link = linkIn(mail);
    expect(link.startsWith(`${base(A)}/api/auth/reset-password/`)).toBe(true);
    const token = new URL(link).pathname.split("/").pop()!;
    expect((await call(authA, A, "/reset-password", { body: { newPassword: "hoa password 2", token }, ip: "10.5.0.1" })).status).toBe(200);
    expect((await call(authA, A, "/reset-password", { body: { newPassword: "hoa password 3", token }, ip: "10.5.0.1" })).status).toBe(400);
    expect((await signIn(authA, A, "hoa@acme.test", "hoa password 1", "10.5.0.2")).status).toBe(401);
    const s = await signIn(authA, A, "hoa@acme.test", "hoa password 2", "10.5.0.3");
    expect(s.status).toBe(200);
    // An unknown address gets the same answer and no mail.
    const before = mails.length;
    expect((await call(authA, A, "/request-password-reset", { body: { email: "ghost@acme.test", redirectTo: "/reset-password" }, ip: "10.5.0.4" })).status).toBe(200);
    expect(mails.length).toBe(before);

    const wrong = await call(authA, A, "/change-password", { body: { currentPassword: "nope nope nope", newPassword: "hoa password 4" }, cookie: s.cookie, ip: "10.5.0.5" });
    expect(wrong.status).toBe(400);
    const changed = await call(authA, A, "/change-password", { body: { currentPassword: "hoa password 2", newPassword: "hoa password 4", revokeOtherSessions: true }, cookie: s.cookie, ip: "10.5.0.6" });
    expect(changed.status).toBe(200);
    expect((await signIn(authA, A, "hoa@acme.test", "hoa password 4", "10.5.0.7")).status).toBe(200);
    expect((await call(authA, A, "/change-password", { body: { currentPassword: "x", newPassword: "short" }, cookie: s.cookie, ip: "10.5.0.8" })).status).toBeGreaterThanOrEqual(400);
  });

  it("lets a person turn on TOTP with backup codes, and asks for a code at each sign-in after", async () => {
    await member(authA, dbA, A, "tuan@acme.test", "tuan password 1");
    const s = await signIn(authA, A, "tuan@acme.test", "tuan password 1", "10.6.0.1");
    const enabled = await call(authA, A, "/two-factor/enable", { body: { password: "tuan password 1" }, cookie: s.cookie, ip: "10.6.0.1" });
    expect(enabled.status).toBe(200);
    const uri = String(enabled.json.totpURI);
    const secret = new URL(uri).searchParams.get("secret")!;
    expect(new URL(uri).searchParams.get("issuer")).toBe("Acme");
    const codes = enabled.json.backupCodes as string[];
    expect(codes.length).toBe(10);
    // The TOTP secret and the backup codes are in the organization's database, encrypted.
    const [u] = await dbA.select().from(schema.authUsers).where(eq(schema.authUsers.email, "tuan@acme.test"));
    const [tf] = await dbA.select().from(schema.authTwoFactors).where(eq(schema.authTwoFactors.userId, u!.id));
    expect(tf?.secret).toBeTruthy();
    expect(tf?.secret).not.toContain(secret);
    expect(tf?.backupCodes).not.toContain(codes[0]!);
    expect((await call(authA, A, "/two-factor/verify-totp", { body: { code: totp(secret) }, cookie: s.cookie, ip: "10.6.0.1" })).status).toBe(200);
    expect((await dbA.select().from(schema.authUsers).where(eq(schema.authUsers.id, u!.id)))[0]?.twoFactorEnabled).toBe(true);

    // The password alone gives no session now: a TOTP code or a backup code finishes the sign-in.
    const half = await signIn(authA, A, "tuan@acme.test", "tuan password 1", "10.6.1.1");
    expect(half.status).toBe(200);
    expect(half.json.twoFactorRedirect).toBe(true);
    expect(half.cookie).not.toContain("session_token");
    expect((await call(authA, A, "/two-factor/verify-totp", { body: { code: "000000" }, cookie: half.cookie, ip: "10.6.1.1" })).status).toBe(401);
    const done = await call(authA, A, "/two-factor/verify-totp", { body: { code: totp(secret) }, cookie: half.cookie, ip: "10.6.1.1" });
    expect(done.status).toBe(200);
    expect(done.cookie).toContain("cw.session_token=");

    const half2 = await signIn(authA, A, "tuan@acme.test", "tuan password 1", "10.6.2.1");
    const byBackup = await call(authA, A, "/two-factor/verify-backup-code", { body: { code: codes[0] }, cookie: half2.cookie, ip: "10.6.2.1" });
    expect(byBackup.status).toBe(200);
    expect(byBackup.cookie).toContain("cw.session_token=");
    const half3 = await signIn(authA, A, "tuan@acme.test", "tuan password 1", "10.6.3.1");
    expect((await call(authA, A, "/two-factor/verify-backup-code", { body: { code: codes[0] }, cookie: half3.cookie, ip: "10.6.3.1" })).status).toBe(401);
  });

  it("holds a password member at MFA setup when the organization's admin requires it", async () => {
    const { resolveSignIn, setMfaRequired, mfaRequired } = await import("@/lib/auth/resolve");
    const hub = { hubUrl: "https://hub.test", sessionKey: "k" };
    const adminMember = await member(authA, dbA, A, "chi@acme.test", "chi password 1", true, "admin");
    await member(authA, dbA, A, "dung@acme.test", "dung password 1");
    const sessionOf = async (email: string, password: string, ip: string) => {
      const s = await signIn(authA, A, email, password, ip);
      return (await authA.api.getSession({ headers: new Headers({ cookie: s.cookie }) }))!;
    };
    const dung = await sessionOf("dung@acme.test", "dung password 1", "10.7.0.1");
    expect(await resolveSignIn(dbA as never, A, dung, hub)).toMatchObject({ kind: "ok", session: { admin: false, login: `dung_${A.hubApp}` } });

    await setMfaRequired(dbA as never, { login: adminMember.login, name: "chi" }, true);
    expect(await mfaRequired(dbA as never)).toBe(true);
    expect((await dbA.select().from(schema.auditLog).where(eq(schema.auditLog.action, "policy.mfa"))).length).toBe(1);
    expect(await resolveSignIn(dbA as never, A, dung, hub)).toMatchObject({ kind: "mfa-setup", login: `dung_${A.hubApp}` });
    // The policy is the organization's: B's members are not held.
    expect(await mfaRequired(dbB as never)).toBe(false);

    // Once the member has TOTP, the workspace opens again.
    const s = await signIn(authA, A, "dung@acme.test", "dung password 1", "10.7.0.2");
    const enabled = await call(authA, A, "/two-factor/enable", { body: { password: "dung password 1" }, cookie: s.cookie, ip: "10.7.0.2" });
    const secret = new URL(String(enabled.json.totpURI)).searchParams.get("secret")!;
    const turnedOn = await call(authA, A, "/two-factor/verify-totp", { body: { code: totp(secret) }, cookie: s.cookie, ip: "10.7.0.2" });
    expect(turnedOn.status).toBe(200);
    // Turning TOTP on renews the session: the new cookie stands for it.
    const after = (await authA.api.getSession({ headers: new Headers({ cookie: turnedOn.cookie.includes("session_token") ? turnedOn.cookie : s.cookie }) }))!;
    expect(after.user.twoFactorEnabled).toBe(true);
    expect(await resolveSignIn(dbA as never, A, after, hub)).toMatchObject({ kind: "ok" });
    await setMfaRequired(dbA as never, { login: adminMember.login, name: "chi" }, false);
  });
});
