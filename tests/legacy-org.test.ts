import { generateKeyPairSync, randomBytes, sign } from "node:crypto";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Client, Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import * as controlSchema from "@/db/control/schema";
import * as schema from "@/db/schema";
import { hubSubjectOf } from "@/lib/auth/hub-session";
import { verify } from "@/lib/hmac";
import { rootOnly } from "@/lib/platform/http";
import { classifyHost, orgHost, routeRequest, singleOrgOf, type OrgStatus } from "@/lib/tenant/host";

// A deployment of one organization becomes an organization of the control plane, its data kept (plan criterion a9):
// pnpm org:import migrates its database (the sign-in tables come in, no row changes), puts its database, bucket, hub
// app creative-workspace and hub secrets in the directory, makes OIDC_* its OIDC connection, and seals its connector
// keys again under the organization's key. A member from before keeps their hub login: the hub knows them by their old
// IdP's `sub` under (creative-workspace, sub), and their first SSO sign-in after the upgrade reaches that login with no
// 409, their spaces as they were. A private installation (WORKSPACE_SINGLE_ORG) serves its one organization on the root
// domain, with no sign-up and no platform console. The pure half always runs; the half on PostgreSQL needs
// TEST_DATABASE_URL (a role that may create databases).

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

describe("a private installation of one organization (WORKSPACE_SINGLE_ORG)", () => {
  const ROOT = "creative.acme.test";
  const statusOf = async (slug: string): Promise<OrgStatus | null> => (slug === "acme" ? "active" : null);

  it("reads the organization's slug from the environment, and refuses a malformed one", () => {
    expect(singleOrgOf({})).toBeNull();
    expect(singleOrgOf({ WORKSPACE_SINGLE_ORG: "acme" })).toBe("acme");
    expect(() => singleOrgOf({ WORKSPACE_SINGLE_ORG: "Acme Corp" })).toThrow();
  });

  it("serves the organization on the root domain, and no other host", async () => {
    expect(classifyHost(ROOT, ROOT, "acme")).toEqual({ kind: "org", slug: "acme" });
    expect(classifyHost(`globex.${ROOT}`, ROOT, "acme")).toEqual({ kind: "none" });
    expect(orgHost("acme", ROOT, "acme")).toBe(ROOT);
    expect(await routeRequest(ROOT, "/", ROOT, statusOf, "acme")).toEqual({ action: "org", slug: "acme" });
    expect(await routeRequest(ROOT, "/library", ROOT, statusOf, "acme")).toEqual({ action: "org", slug: "acme" });
    expect(await routeRequest(`globex.${ROOT}`, "/", ROOT, statusOf, "acme")).toEqual({ action: "not-found" });
    // Without the switch the same host is the platform's root domain.
    expect(await routeRequest(ROOT, "/", ROOT, statusOf, null)).toEqual({ action: "platform", rewrite: "/start" });
  });

  it("has no self sign-up and no platform console", async () => {
    for (const path of ["/start", "/signup", "/platform", "/platform/orgs", "/api/platform/signup", "/api/platform/login"]) {
      expect(await routeRequest(ROOT, path, ROOT, statusOf, "acme")).toEqual({ action: "not-found" });
    }
    const req = new Request(`https://${ROOT}/api/platform/signup`, { method: "POST" });
    expect(rootOnly(req)).toBeNull();
    vi.stubEnv("WORKSPACE_SINGLE_ORG", "acme");
    try {
      expect(rootOnly(req)?.status).toBe(404);
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it("sends no subject to the hub for a member of the import until their SSO sign-in gives their IdP's", () => {
    expect(hubSubjectOf({ hubSubject: null, authUserId: "u1", awaitsIdpSubject: true })).toBeNull();
    expect(hubSubjectOf({ hubSubject: "idp-sub", authUserId: "u1", awaitsIdpSubject: false })).toBe("idp-sub");
    expect(hubSubjectOf({ hubSubject: null, authUserId: "u1", awaitsIdpSubject: false })).toBe("cw:u1");
  });
});

/** The cookies a browser keeps between requests to one host. */
class Jar {
  private readonly m = new Map<string, string>();
  add(res: Response) {
    for (const c of res.headers.getSetCookie()) {
      const [pair, ...attrs] = c.split(";");
      const at = pair!.indexOf("=");
      const name = pair!.slice(0, at).trim();
      const value = pair!.slice(at + 1);
      if (!value || attrs.some((a) => /^\s*max-age=0\s*$/i.test(a))) this.m.delete(name);
      else this.m.set(name, value);
    }
  }
  get header() {
    return [...this.m].map(([k, v]) => `${k}=${v}`).join("; ");
  }
}

const b64url = (b: Buffer | string) => Buffer.from(b).toString("base64url");

describe.skipIf(!PG)("the import of a deployment of one organization on PostgreSQL (TEST_DATABASE_URL)", () => {
  const run = randomBytes(3).toString("hex");
  const names = { legacy: `cw_test_legacy_${run}`, control: `cw_test_legacy_ctl_${run}` };
  const urlOf = (name: string) => {
    const u = new URL(PG!);
    u.pathname = `/${name}`;
    return u.toString();
  };
  const SLUG = `acme-${run}`;
  const APP = "creative-workspace";
  const SESSION_KEY = "k";
  // Made for this run only: no secret is written in the repository.
  const legacyMaster = randomBytes(32).toString("hex");
  const platformMaster = randomBytes(32).toString("hex");
  const HUB_SECRET = `evk_${randomBytes(12).toString("hex")}`;
  const WEBHOOK_SECRET = randomBytes(16).toString("hex");
  const CLIENT_ID = "creative-workspace";
  const CLIENT_SECRET = randomBytes(18).toString("base64url");
  const CONNECTOR_FIELD = `legacy-${randomBytes(8).toString("hex")}`;
  const DRIVE_FIELD = `drive-${randomBytes(8).toString("hex")}`;
  const SUB = { mai: `idp-${run}-mai`, lan: `idp-${run}-lan` };

  const pools: Pool[] = [];
  let control: ReturnType<typeof drizzle<typeof controlSchema>>;
  let db: ReturnType<typeof drizzle<typeof schema>>;
  type Org = import("@/lib/tenant/context").Org;
  let org: Org;
  type Auth = import("@/lib/auth/instance").Auth;
  let auth: Auth;
  let tmp = "";

  // The hub's app-session exchange: a member is (app, subject), their login fixed at their first exchange; a login
  // that another subject holds is refused with 409. It knows the deployment's people already, by their IdP's `sub`.
  const hubLogins = new Map<string, string>([
    [`${APP}\n${SUB.mai}`, `mai_${APP}`],
    [`${APP}\n${SUB.lan}`, `lan_${APP}`],
  ]);
  const exchanges: { subject: string; login: string; status: number }[] = [];
  let tokenN = 0;
  const hubFetchStub = (async (_url: string, init: RequestInit) => {
    const body = String(init.body);
    const h = init.headers as Record<string, string>;
    const parsed = JSON.parse(body) as { app: string; subject: string; login: string };
    const reply = (status: number, payload: unknown) => {
      exchanges.push({ subject: parsed.subject, login: parsed.login, status });
      return Response.json(payload, { status });
    };
    if (parsed.app !== APP || !verify(HUB_SECRET, h["X-Evo-App-Timestamp"]!, body, h["X-Evo-App-Signature"]!)) return reply(401, { error: "bad signature" });
    const key = `${parsed.app}\n${parsed.subject}`;
    if (!hubLogins.has(key)) {
      const login = `${parsed.login}_${parsed.app}`;
      if ([...hubLogins.values()].includes(login)) return reply(409, { error: "login taken by another subject" });
      hubLogins.set(key, login);
    }
    return reply(200, { token: `eva_tok_${++tokenN}_${run}`, token_id: tokenN, login: hubLogins.get(key), admin: false, expires_at: new Date(Date.now() + 3_600_000).toISOString() });
  }) as unknown as typeof fetch;
  const hub = { hubUrl: "https://hub.test", sessionKey: SESSION_KEY, fetch: hubFetchStub };

  // The OIDC provider the deployment signed in with, on this machine.
  let server: Server;
  let issuer = "";
  const idpKeys = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const KID = "legacy-key-1";
  const codes = new Map<string, Record<string, unknown>>();
  const jwt = (claims: Record<string, unknown>) => {
    const head = b64url(JSON.stringify({ alg: "RS256", typ: "JWT", kid: KID }));
    const body = b64url(JSON.stringify(claims));
    return `${head}.${body}.${b64url(sign("sha256", Buffer.from(`${head}.${body}`), idpKeys.privateKey))}`;
  };

  const admin = async (fn: (c: Client) => Promise<unknown>) => {
    const c = new Client({ connectionString: PG });
    await c.connect();
    try {
      await fn(c);
    } finally {
      await c.end();
    }
  };

  const base = () => `http://${SLUG}.creative.test`;
  let ip = 0;
  const send = async (path: string, init: { json?: unknown; jar: Jar; origin?: string | null }) => {
    const headers = new Headers({ "x-forwarded-for": `10.9.${ip++ % 250}.1` });
    if (init.origin !== null) headers.set("origin", base());
    let body: string | undefined;
    if (init.json !== undefined) {
      headers.set("content-type", "application/json");
      body = JSON.stringify(init.json);
    }
    if (init.jar.header) headers.set("cookie", init.jar.header);
    const res = await auth.handler(new Request(`${base()}/api/auth${path}`, { method: body === undefined ? "GET" : "POST", headers, body, redirect: "manual" }));
    init.jar.add(res);
    const text = await res.text();
    let json: Record<string, unknown> = {};
    try {
      json = text ? (JSON.parse(text) as Record<string, unknown>) : {};
    } catch {
      json = {};
    }
    return { status: res.status, json, location: res.headers.get("location") ?? "" };
  };

  /** An OIDC sign-in through the organization's connection: start, the provider's code, the callback. */
  async function oidcSignIn(jar: Jar, claims: Record<string, unknown>) {
    const start = await send("/sign-in/sso", { json: { providerId: "oidc", callbackURL: "/", errorCallbackURL: "/sign-in" }, jar });
    expect(start.status).toBe(200);
    const url = new URL(start.json.url as string);
    expect(url.searchParams.get("redirect_uri")).toBe(`${base()}/api/auth/sso/callback/oidc`);
    const code = randomBytes(12).toString("hex");
    codes.set(code, claims);
    return send(`/sso/callback/oidc?code=${code}&state=${encodeURIComponent(url.searchParams.get("state")!)}`, { jar, origin: null });
  }

  const memberOf = async (login: string) => (await db.select().from(schema.members).where(eq(schema.members.hubLogin, login)))[0]!;

  /** What the deployment holds before the import, as its own columns read it. */
  const legacyRows = async () => {
    const c = new Client({ connectionString: urlOf(names.legacy) });
    await c.connect();
    try {
      const members = await c.query(
        "SELECT id, hub_login, display_name, workspace_role, status, source, email, sso_groups, last_sign_in_at, created_at FROM members ORDER BY hub_login",
      );
      const spaces = await c.query("SELECT id, slug, name, hub_project, created_at FROM spaces ORDER BY slug");
      const spaceMembers = await c.query("SELECT space_id, member_id, role, team_slug, via_sso FROM space_members ORDER BY member_id");
      const imports = await c.query("SELECT id, space_id, provider, name, scope, status, items FROM drive_imports ORDER BY id");
      const keys = await c.query("SELECT connector, added_by, created_at FROM connector_keys ORDER BY connector");
      return { members: members.rows, spaces: spaces.rows, spaceMembers: spaceMembers.rows, imports: imports.rows, keys: keys.rows };
    } finally {
      await c.end();
    }
  };
  let before: Awaited<ReturnType<typeof legacyRows>>;
  let driveId = "";

  async function runImport() {
    const { importLegacyOrg } = await import("@/lib/tenant/legacy");
    const { masterKeysFrom } = await import("@/lib/tenant/keys");
    const { vaultFrom } = await import("@/lib/connectors/vault");
    const { migrateDatabase } = await import("@/lib/tenant/provision-env");
    return importLegacyOrg(
      {
        control: control as never,
        master: masterKeysFrom({ PLATFORM_MASTER_KEY: platformMaster }),
        sessionKey: SESSION_KEY,
        migrate: (url) => migrateDatabase(url),
        legacyVault: vaultFrom({ CONNECTOR_MASTER_KEY: legacyMaster }),
      },
      {
        slug: SLUG,
        name: "Acme",
        databaseUrl: urlOf(names.legacy),
        bucket: "creative-media",
        hubApp: APP,
        hubAppSecret: HUB_SECRET,
        webhookSecret: WEBHOOK_SECRET,
        hubProject: "acme",
        oidc: { issuer, clientId: CLIENT_ID, clientSecret: CLIENT_SECRET },
      },
    );
  }

  beforeAll(async () => {
    const jwk = { ...idpKeys.publicKey.export({ format: "jwk" }), kid: KID, alg: "RS256", use: "sig" };
    server = createServer((req, res) => {
      const url = new URL(req.url ?? "/", issuer);
      const reply = (status: number, body: unknown) => {
        res.writeHead(status, { "content-type": "application/json" });
        res.end(JSON.stringify(body));
      };
      if (url.pathname === "/.well-known/openid-configuration") {
        return reply(200, {
          issuer,
          authorization_endpoint: `${issuer}/authorize`,
          token_endpoint: `${issuer}/token`,
          jwks_uri: `${issuer}/jwks`,
          response_types_supported: ["code"],
          subject_types_supported: ["public"],
          id_token_signing_alg_values_supported: ["RS256"],
          token_endpoint_auth_methods_supported: ["client_secret_basic", "client_secret_post"],
          code_challenge_methods_supported: ["S256"],
        });
      }
      if (url.pathname === "/jwks") return reply(200, { keys: [jwk] });
      if (url.pathname === "/token" && req.method === "POST") {
        let raw = "";
        req.on("data", (c: Buffer) => (raw += c.toString()));
        req.on("end", () => {
          const form = new URLSearchParams(raw);
          const claims = codes.get(form.get("code") ?? "");
          if (!claims) return reply(400, { error: "invalid_grant" });
          codes.delete(form.get("code")!);
          const now = Math.floor(Date.now() / 1000);
          reply(200, {
            access_token: randomBytes(16).toString("hex"),
            token_type: "Bearer",
            expires_in: 300,
            id_token: jwt({ iss: issuer, aud: CLIENT_ID, iat: now, exp: now + 300, email_verified: true, ...claims }),
          });
        });
        return;
      }
      reply(404, { error: "not_found" });
    });
    await new Promise<void>((done) => server.listen(0, "127.0.0.1", done));
    issuer = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;

    await admin(async (c) => {
      await c.query(`CREATE DATABASE ${c.escapeIdentifier(names.legacy)}`);
      await c.query(`CREATE DATABASE ${c.escapeIdentifier(names.control)}`);
    });

    // The deployment as it ran before sign-in accounts: its migrations up to 0019 alone.
    tmp = mkdtempSync(join(tmpdir(), "cw-legacy-"));
    cpSync("drizzle", tmp, { recursive: true });
    const journalPath = join(tmp, "meta", "_journal.json");
    const journal = JSON.parse(readFileSync(journalPath, "utf8")) as { entries: { idx: number }[] };
    journal.entries = journal.entries.filter((e) => e.idx <= 19);
    writeFileSync(journalPath, JSON.stringify(journal));
    const legacyPool = new Pool({ connectionString: urlOf(names.legacy), max: 1 });
    try {
      await migrate(drizzle(legacyPool), { migrationsFolder: tmp });
      const { vaultFrom } = await import("@/lib/connectors/vault");
      const { vaultId } = await import("@/lib/drive/store");
      const legacyVault = vaultFrom({ CONNECTOR_MASTER_KEY: legacyMaster });
      const c = await legacyPool.connect();
      try {
        // Its members came through the env OIDC sign-in: a login <handle>_creative-workspace, no subject kept.
        const m = await c.query(
          `INSERT INTO members (hub_login, display_name, workspace_role, email, source, sso_groups, last_sign_in_at)
           VALUES ('mai_${APP}', 'Mai Tran', 'author', 'mai@acme.test', 'sso', '["design"]', now() - interval '3 days'),
                  ('lan_${APP}', 'Lan Vo', 'reader', 'lan@acme.test', 'sso', '[]', now() - interval '5 days')
           RETURNING id, hub_login`,
        );
        const mai = m.rows.find((r) => r.hub_login === `mai_${APP}`)!.id as string;
        const s = await c.query(`INSERT INTO spaces (slug, name, hub_project) VALUES ('lumen', 'Lumen', 'acme') RETURNING id`);
        await c.query(`INSERT INTO space_members (space_id, member_id, role) VALUES ($1, $2, 'team_lead')`, [s.rows[0].id, mai]);
        const sealed = legacyVault.seal("openai", { apiKey: CONNECTOR_FIELD });
        await c.query(`INSERT INTO connector_keys (connector, box, master_id, added_by) VALUES ('openai', $1, $2, 'mai_${APP}')`, [sealed.box, sealed.masterId]);
        const d = await c.query(
          `INSERT INTO drive_imports (space_id, provider, name, scope, created_by) VALUES ($1, 'gdrive', 'Brand assets', '{}', 'mai_${APP}') RETURNING id`,
          [s.rows[0].id],
        );
        driveId = d.rows[0].id as string;
        await c.query(`UPDATE drive_imports SET credential = $1 WHERE id = $2`, [JSON.stringify(legacyVault.seal(vaultId(driveId), { token: DRIVE_FIELD })), driveId]);
      } finally {
        c.release();
      }
    } finally {
      await legacyPool.end();
    }
    before = await legacyRows();

    const controlPool = new Pool({ connectionString: urlOf(names.control), max: 2 });
    pools.push(controlPool);
    control = drizzle(controlPool, { schema: controlSchema });
    await migrate(control, { migrationsFolder: "drizzle-control" });
  }, 120_000);

  afterAll(async () => {
    if (server) await new Promise((done) => server.close(done));
    for (const p of pools) await p.end();
    const { orgPools } = await import("@/db/pools");
    await orgPools().close();
    if (tmp) rmSync(tmp, { recursive: true, force: true });
    await admin(async (c) => {
      for (const name of Object.values(names)) await c.query(`DROP DATABASE IF EXISTS ${c.escapeIdentifier(name)} WITH (FORCE)`);
    });
  }, 60_000);

  it("makes the deployment an organization of the control plane, its data unchanged", async () => {
    const report = await runImport();
    expect(report).toEqual({ slug: SLUG, created: true, membersAwaitingSso: 2, oidc: "on", resealed: 2, unopened: 0 });

    // The rows the deployment had are as they were, and the sign-in tables are there.
    expect(await legacyRows()).toEqual(before);
    const pool = new Pool({ connectionString: urlOf(names.legacy), max: 2 });
    pools.push(pool);
    db = drizzle(pool, { schema });
    expect(await db.select().from(schema.authUsers)).toEqual([]);
    expect(await db.select().from(schema.invites)).toEqual([]);

    // The directory holds its database, bucket, the same hub app and its secrets, sealed.
    const [row] = await control.select().from(controlSchema.orgs).where(eq(controlSchema.orgs.slug, SLUG));
    expect(row).toMatchObject({ status: "active", bucket: "creative-media", hubApp: APP, hubProject: "acme" });
    expect(JSON.stringify(row)).not.toContain(HUB_SECRET);
    expect(JSON.stringify(row)).not.toContain(WEBHOOK_SECRET);
    expect(JSON.stringify(row)).not.toContain(names.legacy);
    const { pgDirectory } = await import("@/lib/tenant/directory");
    const { masterKeysFrom, keyId } = await import("@/lib/tenant/keys");
    const master = masterKeysFrom({ PLATFORM_MASTER_KEY: platformMaster });
    org = (await pgDirectory(control as never, master).bySlug(SLUG))!;
    expect(org).toMatchObject({ databaseUrl: urlOf(names.legacy), hubApp: APP, hubAppSecret: HUB_SECRET, webhookSecret: WEBHOOK_SECRET });

    // OIDC_* is the organization's OIDC connection, on, its client secret sealed.
    const [conn] = await db.select().from(schema.ssoConnections).where(eq(schema.ssoConnections.id, "oidc"));
    expect(conn).toMatchObject({ enabled: true, issuer, clientId: CLIENT_ID });
    expect(conn!.clientSecretSealed).toBeTruthy();
    expect(conn!.clientSecretSealed).not.toContain(CLIENT_SECRET);

    // The connector key and the drive credential open under the organization's key, which no longer needs the old one.
    const { orgVault } = await import("@/lib/connectors/vault");
    const { vaultId } = await import("@/lib/drive/store");
    const vault = orgVault(org, master);
    const [key] = await db.select().from(schema.connectorKeys);
    expect(key!.masterId).toBe(keyId(org.dataKey!));
    expect(vault.open("openai", key!)).toEqual({ apiKey: CONNECTOR_FIELD });
    const [imp] = await db.select().from(schema.driveImports).where(eq(schema.driveImports.id, driveId));
    expect(vault.open(vaultId(driveId), imp!.credential!)).toEqual({ token: DRIVE_FIELD });

    // Its people wait for their IdP's subject.
    expect(await memberOf(`mai_${APP}`)).toMatchObject({ hubSubject: null, authUserId: null, awaitsIdpSubject: true });

    const { buildAuth } = await import("@/lib/auth/instance");
    auth = buildAuth(org, { config: { rootDomain: "creative.test", sessionKey: SESSION_KEY, publicScheme: "http" }, sendMail: async () => {} });
  }, 120_000);

  it("brings a member's first SSO sign-in after the upgrade to their old hub login, with their old spaces", async () => {
    const { resolveSignIn } = await import("@/lib/auth/resolve");
    const { mySpaces } = await import("@/lib/kg/context");
    const jar = new Jar();
    const cb = await oidcSignIn(jar, { sub: SUB.mai, email: "mai@acme.test", name: "Mai Tran", preferred_username: "mai", groups: ["design"] });
    expect(cb.status).toBe(302);
    expect(new URL(cb.location, base()).searchParams.get("error")).toBeNull();
    const signedIn = await auth.api.getSession({ headers: new Headers({ cookie: jar.header }) });
    expect(signedIn).toBeTruthy();

    const mai = await memberOf(`mai_${APP}`);
    expect(mai).toMatchObject({ hubSubject: SUB.mai, awaitsIdpSubject: false, authUserId: signedIn!.user.id, workspaceRole: "author" });
    expect(await db.select().from(schema.members)).toHaveLength(2);

    const resolved = await resolveSignIn(db as never, org, signedIn!, hub);
    expect(resolved).toMatchObject({ kind: "ok", session: { org: SLUG, login: `mai_${APP}`, admin: false } });
    expect(resolved!.kind === "ok" && resolved!.session.token).toMatch(/^eva_tok_/);
    expect(exchanges).toEqual([{ subject: SUB.mai, login: "mai", status: 200 }]);
    expect((await mySpaces(db as never, `mai_${APP}`)).map((s) => ({ slug: s.slug, role: s.role }))).toEqual([{ slug: "lumen", role: "team_lead" }]);
  }, 60_000);

  it("sends a member who got a password before their SSO sign-in to no other subject, so the hub refuses nothing", async () => {
    const { resolveSignIn } = await import("@/lib/auth/resolve");
    // Lan was given a password account before signing in through SSO.
    const userId = `u-lan-${run}`;
    await db.insert(schema.authUsers).values({ id: userId, name: "Lan Vo", email: "lan@acme.test", emailVerified: true });
    await db.update(schema.members).set({ authUserId: userId }).where(eq(schema.members.hubLogin, `lan_${APP}`));
    const early = await resolveSignIn(db as never, org, { session: { id: `s-lan-${run}`, expiresAt: new Date(Date.now() + 3_600_000) }, user: { id: userId } }, hub);
    expect(early).toMatchObject({ kind: "ok", session: { login: `lan_${APP}`, token: "" } });
    expect(exchanges.filter((e) => e.status !== 200)).toEqual([]);
    expect(exchanges.map((e) => e.subject)).not.toContain(`cw:${userId}`);
    // What would have happened: a subject of the account is refused on the login the IdP's `sub` holds.
    expect(hubSubjectOf({ hubSubject: null, authUserId: userId, awaitsIdpSubject: false })).toBe(`cw:${userId}`);

    // Their SSO sign-in gives the IdP's `sub`, and the hub session of the same login.
    const jar = new Jar();
    const cb = await oidcSignIn(jar, { sub: SUB.lan, email: "lan@acme.test", name: "Lan Vo", preferred_username: "lan" });
    expect(new URL(cb.location, base()).searchParams.get("error")).toBeNull();
    const signedIn = await auth.api.getSession({ headers: new Headers({ cookie: jar.header }) });
    expect(signedIn!.user.id).toBe(userId);
    const resolved = await resolveSignIn(db as never, org, signedIn!, hub);
    expect(resolved).toMatchObject({ kind: "ok", session: { login: `lan_${APP}` } });
    expect(resolved!.kind === "ok" && resolved!.session.token).toMatch(/^eva_tok_/);
    expect(exchanges.at(-1)).toEqual({ subject: SUB.lan, login: "lan", status: 200 });
    expect(exchanges.filter((e) => e.status !== 200)).toEqual([]);
  }, 60_000);

  it("changes nothing it already did when run again", async () => {
    // A member who came after the import (an invitation) takes a subject of their own account, not the IdP's.
    await db.insert(schema.members).values({ hubLogin: `hoa_${APP}`, displayName: "Hoa Le", email: "hoa@acme.test", source: "invite", status: "active" });
    const keyBefore = (await db.select().from(schema.connectorKeys))[0]!;
    const report = await runImport();
    expect(report).toEqual({ slug: SLUG, created: false, membersAwaitingSso: 0, oidc: "on", resealed: 0, unopened: 0 });
    expect(await memberOf(`hoa_${APP}`)).toMatchObject({ awaitsIdpSubject: false });
    expect(await memberOf(`mai_${APP}`)).toMatchObject({ hubSubject: SUB.mai, awaitsIdpSubject: false });
    expect((await db.select().from(schema.connectorKeys))[0]).toEqual(keyBefore);
    expect(await db.select().from(schema.ssoConnections).where(eq(schema.ssoConnections.id, "oidc"))).toHaveLength(1);
    const { pgDirectory } = await import("@/lib/tenant/directory");
    const { masterKeysFrom } = await import("@/lib/tenant/keys");
    const again = (await pgDirectory(control as never, masterKeysFrom({ PLATFORM_MASTER_KEY: platformMaster })).bySlug(SLUG))!;
    expect(again.dataKey!.equals(org.dataKey!)).toBe(true);
  }, 60_000);

  it("refuses a slug another organization holds", async () => {
    const { createOrg } = await import("@/lib/tenant/provision");
    const { markDone } = await import("@/lib/tenant/provision");
    const other = `globex-${run}`;
    await createOrg(control as never, { slug: other, name: "Globex", status: "active" });
    await markDone(control as never, other, "data-key");
    const { importLegacyOrg, ImportError } = await import("@/lib/tenant/legacy");
    const { masterKeysFrom } = await import("@/lib/tenant/keys");
    await expect(
      importLegacyOrg(
        { control: control as never, master: masterKeysFrom({ PLATFORM_MASTER_KEY: platformMaster }), sessionKey: SESSION_KEY, migrate: async () => {} },
        { slug: other, name: "Acme", databaseUrl: urlOf(names.legacy), bucket: "b", hubApp: APP, hubAppSecret: HUB_SECRET, webhookSecret: WEBHOOK_SECRET },
      ),
    ).rejects.toBeInstanceOf(ImportError);
  });
});
