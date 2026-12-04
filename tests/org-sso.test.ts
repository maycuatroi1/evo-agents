import { execFileSync } from "node:child_process";
import { createPrivateKey, generateKeyPairSync, randomBytes, sign, type KeyObject } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { inflateRawSync } from "node:zlib";
import { and, eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Client, Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { SignedXml } from "xml-crypto";
import * as schema from "@/db/schema";
import type { Mail } from "@/lib/mail";
import type { Org } from "@/lib/tenant/context";

// An organization's own SSO (plan criterion a7): the admin sets OIDC (issuer, client id, client secret) and SAML 2.0
// (the IdP's metadata) on the Access screen, tests a sign-in while the connection is off, then turns it on. A first
// SSO sign-in makes the member and the account at once, with the roles the group mappings give its groups (the OIDC
// `groups` claim, the SAML group attribute). With "SSO required" on, members get in through SSO alone, and admins with
// a password plus TOTP. A SAML response with a bad signature, another audience or an expired assertion is refused. OIDC
// runs against a provider on this machine (discovery, token endpoint, keys); SAML against responses signed here with a
// key and certificate made for the run. Needs TEST_DATABASE_URL (a role that may create databases) and openssl.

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

describe.skipIf(!PG)("an organization's SSO on PostgreSQL (TEST_DATABASE_URL)", () => {
  const run = randomBytes(3).toString("hex");
  const dbName = `cw_test_sso_${run}`;
  const dbUrl = (() => {
    const u = new URL(PG!);
    u.pathname = `/${dbName}`;
    return u.toString();
  })();
  const A: Org = {
    id: `org-sso-${run}`,
    slug: `sso-${run}`,
    name: "Acme",
    status: "active",
    databaseUrl: dbUrl,
    bucket: "media-sso",
    hubApp: "cw-sso",
    hubProject: null,
    dataKey: randomBytes(32),
    hubAppSecret: null,
  };
  const SESSION_KEY = "k";
  const base = `http://${A.slug}.creative.test`;
  const authBase = `${base}/api/auth`;
  const ACS = `${authBase}/sso/saml2/sp/acs/saml`;
  const SP_ENTITY = `${authBase}/sso/saml2/sp/metadata?providerId=saml`;
  const IDP_ENTITY = "https://idp.acme-saml.test/metadata";
  const CLIENT_ID = "creative-workspace";
  // Made for this run only: no client secret is written in the repository.
  const CLIENT_SECRET = randomBytes(18).toString("base64url");
  const admin = { id: null, login: "boss_cw-sso", name: "The Boss", role: "admin" as const, status: "active" as const };
  const ADMIN_EMAIL = "boss@acme.test";
  const ADMIN_PASSWORD = randomBytes(12).toString("base64url");
  const mails: Mail[] = [];

  let pool: Pool;
  type Db = ReturnType<typeof drizzle<typeof schema>>;
  let db: Db;
  type Auth = import("@/lib/auth/instance").Auth;
  let auth: Auth;
  let adminJar: Jar;

  // The OIDC provider on this machine.
  let server: Server;
  let issuer = "";
  const idpKeys = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const strangerKeys = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const KID = "test-key-1";
  type Claims = Record<string, unknown> & { sub: string; email: string };
  const codes = new Map<string, { claims: Claims; key?: KeyObject; aud?: string }>();
  const tokenCalls: { basic: string | null; verifier: string | null; redirectUri: string | null }[] = [];

  const jwt = (claims: Record<string, unknown>, key: KeyObject) => {
    const head = b64url(JSON.stringify({ alg: "RS256", typ: "JWT", kid: KID }));
    const body = b64url(JSON.stringify(claims));
    return `${head}.${body}.${b64url(sign("sha256", Buffer.from(`${head}.${body}`), key))}`;
  };

  // The SAML IdP's key and certificate, made with openssl for the run.
  let samlKey = "";
  let samlCertPem = "";
  let samlCertB64 = "";

  const pg = async (fn: (c: Client) => Promise<unknown>) => {
    const c = new Client({ connectionString: PG });
    await c.connect();
    try {
      await fn(c);
    } finally {
      await c.end();
    }
  };

  let ip = 0;
  const send = async (path: string, init: { json?: unknown; form?: Record<string, string>; jar?: Jar; origin?: string | null } = {}) => {
    const headers = new Headers({ "x-forwarded-for": `10.7.${ip++ % 250}.1` });
    if (init.origin !== null) headers.set("origin", init.origin ?? base);
    let body: string | undefined;
    if (init.json !== undefined) {
      headers.set("content-type", "application/json");
      body = JSON.stringify(init.json);
    }
    if (init.form) {
      headers.set("content-type", "application/x-www-form-urlencoded");
      body = new URLSearchParams(init.form).toString();
    }
    if (init.jar?.header) headers.set("cookie", init.jar.header);
    const res = await auth.handler(new Request(path.startsWith("http") ? path : `${authBase}${path}`, { method: body === undefined ? "GET" : "POST", headers, body, redirect: "manual" }));
    init.jar?.add(res);
    const setCookies = res.headers.getSetCookie();
    const text = await res.text();
    let json: Record<string, unknown> = {};
    try {
      json = text ? (JSON.parse(text) as Record<string, unknown>) : {};
    } catch {
      json = {};
    }
    return {
      status: res.status,
      json,
      location: res.headers.get("location") ?? "",
      session: setCookies.some((c) => /^cw\.session_token=[^;]+/.test(c)),
    };
  };

  const passwordSignIn = (email: string, password: string, jar = new Jar()) => send("/sign-in/email", { json: { email, password }, jar });

  const errorOf = (location: string) => new URL(location, base).searchParams.get("error");

  /** An OIDC sign-in through the plugin: the authorization URL it gives, the provider's code, then the callback. */
  async function oidcSignIn(jar: Jar, claims: Claims, opts: { key?: KeyObject; aud?: string; callbackURL?: string; errorCallbackURL?: string } = {}) {
    const start = await send("/sign-in/sso", {
      json: { providerId: "oidc", callbackURL: opts.callbackURL ?? "/", errorCallbackURL: opts.errorCallbackURL ?? "/sign-in" },
      jar,
    });
    if (start.status !== 200) return { start, callback: null };
    const url = new URL(start.json.url as string);
    expect(`${url.origin}${url.pathname}`).toBe(`${issuer}/authorize`);
    expect(url.searchParams.get("client_id")).toBe(CLIENT_ID);
    expect(url.searchParams.get("redirect_uri")).toBe(`${authBase}/sso/callback/oidc`);
    expect(url.searchParams.get("code_challenge_method")).toBe("S256");
    const code = randomBytes(12).toString("hex");
    codes.set(code, { claims, key: opts.key, aud: opts.aud });
    const callback = await send(`/sso/callback/oidc?code=${code}&state=${encodeURIComponent(url.searchParams.get("state")!)}`, { jar, origin: null });
    return { start, callback };
  }

  /** The start of a SAML sign-in: the AuthnRequest's ID (the response answers it) and the RelayState. */
  async function samlStart(jar: Jar) {
    const start = await send("/sign-in/sso", { json: { providerId: "saml", callbackURL: "/", errorCallbackURL: "/sign-in" }, jar });
    expect(start.status).toBe(200);
    const url = new URL(start.json.url as string);
    const request = inflateRawSync(Buffer.from(url.searchParams.get("SAMLRequest")!, "base64")).toString("utf8");
    expect(request).toContain(`AssertionConsumerServiceURL="${ACS}"`);
    expect(request).toContain(SP_ENTITY.replace(/&/g, "&amp;"));
    return { id: /\bID="([^"]+)"/.exec(request)![1]!, relayState: url.searchParams.get("RelayState")! };
  }

  interface SamlOpts {
    inResponseTo: string;
    email: string;
    name: string;
    groups: string[];
    audience?: string;
    /** Minutes from now the assertion stops being valid; negative for an expired one. */
    validFor?: number;
  }

  /** A SAML response from the IdP, its assertion signed with the IdP's key (RSA-SHA256, exclusive c14n). */
  function samlResponse(o: SamlOpts): string {
    const now = Date.now();
    const iso = (ms: number) => new Date(ms).toISOString().replace(/\.\d{3}Z$/, "Z");
    const validFor = o.validFor ?? 10;
    const issued = validFor > 0 ? now : now + (validFor - 20) * 60_000;
    const until = now + validFor * 60_000;
    const rid = `_r${randomBytes(16).toString("hex")}`;
    const aid = `_a${randomBytes(16).toString("hex")}`;
    const attr = (name: string, values: string[]) =>
      `<saml:Attribute Name="${name}" NameFormat="urn:oasis:names:tc:SAML:2.0:attrname-format:basic">${values.map((v) => `<saml:AttributeValue xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:type="xs:string">${v}</saml:AttributeValue>`).join("")}</saml:Attribute>`;
    const xml =
      `<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="${rid}" Version="2.0" IssueInstant="${iso(issued)}" Destination="${ACS}" InResponseTo="${o.inResponseTo}">` +
      `<saml:Issuer>${IDP_ENTITY}</saml:Issuer>` +
      `<samlp:Status><samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/></samlp:Status>` +
      `<saml:Assertion ID="${aid}" Version="2.0" IssueInstant="${iso(issued)}">` +
      `<saml:Issuer>${IDP_ENTITY}</saml:Issuer>` +
      `<saml:Subject><saml:NameID Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress">${o.email}</saml:NameID>` +
      `<saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer"><saml:SubjectConfirmationData NotOnOrAfter="${iso(until)}" Recipient="${ACS}" InResponseTo="${o.inResponseTo}"/></saml:SubjectConfirmation></saml:Subject>` +
      `<saml:Conditions NotBefore="${iso(issued - 60_000)}" NotOnOrAfter="${iso(until)}"><saml:AudienceRestriction><saml:Audience>${(o.audience ?? SP_ENTITY).replace(/&/g, "&amp;")}</saml:Audience></saml:AudienceRestriction></saml:Conditions>` +
      `<saml:AuthnStatement AuthnInstant="${iso(issued)}" SessionIndex="${aid}"><saml:AuthnContext><saml:AuthnContextClassRef>urn:oasis:names:tc:SAML:2.0:ac:classes:PasswordProtectedTransport</saml:AuthnContextClassRef></saml:AuthnContext></saml:AuthnStatement>` +
      `<saml:AttributeStatement>${attr("email", [o.email])}${attr("displayName", [o.name])}${attr("groups", o.groups)}</saml:AttributeStatement>` +
      `</saml:Assertion></samlp:Response>`;
    const sig = new SignedXml({
      privateKey: samlKey,
      publicCert: samlCertPem,
      signatureAlgorithm: "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256",
      canonicalizationAlgorithm: "http://www.w3.org/2001/10/xml-exc-c14n#",
    });
    sig.addReference({
      xpath: "//*[local-name(.)='Assertion']",
      transforms: ["http://www.w3.org/2000/09/xmldsig#enveloped-signature", "http://www.w3.org/2001/10/xml-exc-c14n#"],
      digestAlgorithm: "http://www.w3.org/2001/04/xmlenc#sha256",
    });
    sig.computeSignature(xml, { location: { reference: "//*[local-name(.)='Assertion']/*[local-name(.)='Issuer']", action: "after" } });
    return sig.getSignedXml();
  }

  const postSaml = (jar: Jar, xml: string, relayState: string) =>
    send("/sso/saml2/sp/acs/saml", { form: { SAMLResponse: Buffer.from(xml).toString("base64"), RelayState: relayState }, jar, origin: "https://idp.acme-saml.test" });

  const idpMetadata = () =>
    `<md:EntityDescriptor xmlns:md="urn:oasis:names:tc:SAML:2.0:metadata" entityID="${IDP_ENTITY}">` +
    `<md:IDPSSODescriptor WantAuthnRequestsSigned="false" protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">` +
    `<md:KeyDescriptor use="signing"><ds:KeyInfo xmlns:ds="http://www.w3.org/2000/09/xmldsig#"><ds:X509Data><ds:X509Certificate>${samlCertB64}</ds:X509Certificate></ds:X509Data></ds:KeyInfo></md:KeyDescriptor>` +
    `<md:NameIDFormat>urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress</md:NameIDFormat>` +
    `<md:SingleSignOnService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect" Location="https://idp.acme-saml.test/sso"/>` +
    `</md:IDPSSODescriptor></md:EntityDescriptor>`;

  const memberByEmail = async (email: string) => (await db.select().from(schema.members).where(eq(schema.members.email, email)))[0];
  const connection = async (id: "oidc" | "saml") => (await db.select().from(schema.ssoConnections).where(eq(schema.ssoConnections.id, id)))[0];

  beforeAll(async () => {
    // The OIDC provider: discovery, keys and the token endpoint (client_secret_basic, PKCE).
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
          const basic = req.headers.authorization?.startsWith("Basic ") ? Buffer.from(req.headers.authorization.slice(6), "base64").toString() : null;
          tokenCalls.push({ basic, verifier: form.get("code_verifier"), redirectUri: form.get("redirect_uri") });
          const viaPost = form.get("client_id") === CLIENT_ID && form.get("client_secret") === CLIENT_SECRET;
          if (basic !== `${encodeURIComponent(CLIENT_ID)}:${encodeURIComponent(CLIENT_SECRET)}` && basic !== `${CLIENT_ID}:${CLIENT_SECRET}` && !viaPost) {
            return reply(401, { error: "invalid_client" });
          }
          const grant = codes.get(form.get("code") ?? "");
          if (!grant || !form.get("code_verifier")) return reply(400, { error: "invalid_grant" });
          codes.delete(form.get("code")!);
          const now = Math.floor(Date.now() / 1000);
          const idToken = jwt({ iss: issuer, aud: grant.aud ?? CLIENT_ID, iat: now, exp: now + 300, email_verified: true, ...grant.claims }, grant.key ?? idpKeys.privateKey);
          reply(200, { access_token: randomBytes(16).toString("hex"), token_type: "Bearer", expires_in: 300, id_token: idToken });
        });
        return;
      }
      reply(404, { error: "not_found" });
    });
    await new Promise<void>((done) => server.listen(0, "127.0.0.1", done));
    issuer = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;

    // The SAML IdP's key and self-signed certificate.
    const dir = mkdtempSync(join(tmpdir(), "cw-saml-"));
    try {
      execFileSync("openssl", ["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256", "-days", "2", "-subj", "/CN=idp.acme-saml.test", "-keyout", join(dir, "key.pem"), "-out", join(dir, "cert.pem")], {
        stdio: "ignore",
      });
      samlKey = createPrivateKey(readFileSync(join(dir, "key.pem"))).export({ format: "pem", type: "pkcs8" }).toString();
      samlCertPem = readFileSync(join(dir, "cert.pem"), "utf8");
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
    samlCertB64 = samlCertPem.replace(/-----(BEGIN|END) CERTIFICATE-----/g, "").replace(/\s+/g, "");

    await pg(async (c) => c.query(`CREATE DATABASE ${c.escapeIdentifier(dbName)}`));
    pool = new Pool({ connectionString: dbUrl, max: 3 });
    db = drizzle(pool, { schema });
    await migrate(db, { migrationsFolder: "drizzle" });
    await db.insert(schema.spaces).values({ slug: "lumen", name: "Lumen" });
    const { addMapping } = await import("@/lib/access/store");
    await addMapping(db as never, admin, { claim: "design-leads", workspaceRole: "author", space: "lumen", spaceRole: "team_lead" });
    await addMapping(db as never, admin, { claim: "SG-Readers", workspaceRole: "reader", space: null, spaceRole: null });
    await addMapping(db as never, admin, { claim: "SG-Admins", workspaceRole: "admin", space: null, spaceRole: null });
    const { buildAuth } = await import("@/lib/auth/instance");
    auth = buildAuth(A, { config: { rootDomain: "creative.test", sessionKey: SESSION_KEY, publicScheme: "http" }, sendMail: async (m) => void mails.push(m) });
    const { createPasswordMember } = await import("@/lib/auth/accounts");
    await createPasswordMember(db as never, A, auth, { email: ADMIN_EMAIL, name: admin.name, password: ADMIN_PASSWORD, role: "admin", emailVerified: true });
    adminJar = new Jar();
    expect((await passwordSignIn(ADMIN_EMAIL, ADMIN_PASSWORD, adminJar)).status).toBe(200);
  }, 120_000);

  afterAll(async () => {
    if (server) await new Promise((done) => server.close(done));
    await pool?.end();
    const { orgPools } = await import("@/db/pools");
    await orgPools().close();
    await pg(async (c) => c.query(`DROP DATABASE IF EXISTS ${c.escapeIdentifier(dbName)} WITH (FORCE)`));
  }, 60_000);

  it("shows the IdP what to point at: the OIDC redirect URI, the SAML SP entity ID and ACS URL", async () => {
    const { spUrls } = await import("@/lib/auth/sso-connections");
    expect(spUrls(authBase)).toEqual({ oidcRedirectUri: `${authBase}/sso/callback/oidc`, samlEntityId: SP_ENTITY, samlAcsUrl: ACS });
  });

  it("keeps the OIDC client secret sealed, and closes the plugin's own provider routes", async () => {
    const { saveOidc, listConnections } = await import("@/lib/auth/sso-connections");
    const { orgKeyMaterial } = await import("@/lib/auth/keys");
    await expect(saveOidc(db as never, orgKeyMaterial(A, SESSION_KEY), admin, { issuer: "http://idp.example.com", clientId: CLIENT_ID, clientSecret: CLIENT_SECRET })).rejects.toMatchObject({
      status: 400,
    });
    await saveOidc(db as never, orgKeyMaterial(A, SESSION_KEY), admin, { issuer, clientId: CLIENT_ID, clientSecret: CLIENT_SECRET });
    const row = await connection("oidc");
    expect(row!.clientSecretSealed).toBeTruthy();
    expect(row!.clientSecretSealed).not.toContain(CLIENT_SECRET);
    expect(JSON.stringify(await listConnections(db as never))).not.toContain(CLIENT_SECRET);
    expect((await listConnections(db as never))[0]).toMatchObject({ id: "oidc", issuer, clientId: CLIENT_ID, hasSecret: true, enabled: false, lastTest: null });
    // Under another organization's key the box does not open.
    const { openSecret } = await import("@/lib/tenant/keys");
    expect(openSecret(orgKeyMaterial(A, SESSION_KEY), "sso-client-secret:oidc", row!.clientSecretSealed!)).toBe(CLIENT_SECRET);
    expect(() => openSecret(randomBytes(32), "sso-client-secret:oidc", row!.clientSecretSealed!)).toThrow();
    // No signed-in person registers an IdP of their own through the plugin.
    const reg = await send("/sso/register", { json: { providerId: "mine", issuer, domain: "acme.test", oidcConfig: { clientId: "x", clientSecret: "y" } }, jar: adminJar });
    expect(reg.status).toBe(404);
    expect((await send("/sso/providers", { jar: adminJar })).status).toBe(404);
  });

  it("lets only an admin test a connection that is off; the test keeps what came back and makes no session", async () => {
    const anonymous = await oidcSignIn(new Jar(), { sub: "u-test", email: "nobody@acme.test" });
    expect(anonymous.start.status).toBe(403);
    expect(anonymous.start.json.code).toBe("SSO_DISABLED");
    const { setConnectionEnabled } = await import("@/lib/auth/sso-connections");
    await expect(setConnectionEnabled(db as never, admin, "oidc", true)).rejects.toMatchObject({ status: 409 });

    const t = await oidcSignIn(adminJar, { sub: "u-test", email: "tester@acme.test", name: "Tess Ter", groups: ["design-leads"] }, { callbackURL: "/access?sso_test=1", errorCallbackURL: "/access?sso_test=1" });
    expect(t.callback!.status).toBe(302);
    expect(errorOf(t.callback!.location)).toBe("SSO_TEST_PASSED");
    expect(t.callback!.session).toBe(false);
    const call = tokenCalls.at(-1)!;
    expect(call.verifier).toBeTruthy();
    expect(call.redirectUri).toBe(`${authBase}/sso/callback/oidc`);
    const row = await connection("oidc");
    expect(row!.enabled).toBe(false);
    expect(row!.lastTest).toMatchObject({ ok: true, email: "tester@acme.test", name: "Tess Ter", groups: ["design-leads"] });
    expect(await memberByEmail("tester@acme.test")).toBeUndefined();
    const audits = await db.select().from(schema.auditLog).where(eq(schema.auditLog.action, "sso.test"));
    expect(audits).toHaveLength(1);
  });

  it("makes the member and the account at a first OIDC sign-in, with the roles of its groups", async () => {
    const { setConnectionEnabled } = await import("@/lib/auth/sso-connections");
    await setConnectionEnabled(db as never, admin, "oidc", true);
    const jar = new Jar();
    const r = await oidcSignIn(jar, { sub: "u-100", email: "Linh@Acme.test", name: "Linh Pham", groups: ["design-leads", "unmapped"] });
    expect(r.callback!.status).toBe(302);
    expect(errorOf(r.callback!.location)).toBeNull();
    expect(r.callback!.session).toBe(true);
    const m = await memberByEmail("linh@acme.test");
    expect(m).toMatchObject({ status: "active", workspaceRole: "author", displayName: "Linh Pham" });
    expect(m!.authUserId).toBeTruthy();
    const [space] = await db.select().from(schema.spaces).where(eq(schema.spaces.slug, "lumen"));
    const [sm] = await db.select().from(schema.spaceMembers).where(and(eq(schema.spaceMembers.memberId, m!.id), eq(schema.spaceMembers.spaceId, space!.id)));
    expect(sm).toMatchObject({ role: "team_lead", viaSso: true });
    const session = await auth.api.getSession({ headers: new Headers({ cookie: jar.header }) });
    expect(session?.user.id).toBe(m!.authUserId);

    // The next sign-in follows the groups the IdP sends now.
    const again = await oidcSignIn(new Jar(), { sub: "u-100", email: "linh@acme.test", name: "Linh Pham", groups: ["SG-Readers"] });
    expect(again.callback!.session).toBe(true);
    expect((await memberByEmail("linh@acme.test"))!.workspaceRole).toBe("reader");
    expect(await db.select().from(schema.members).where(eq(schema.members.email, "linh@acme.test"))).toHaveLength(1);
  });

  it("starts an OIDC sign-in from a direct auth.api call, as GET /api/auth/login does, with the issuer trusted", async () => {
    // Its origins were worked out when the instance was made, before the connection was saved.
    const started = await auth.api.signInSSO({
      body: { providerId: "oidc", callbackURL: "/", errorCallbackURL: "/sign-in" },
      headers: new Headers(),
      returnHeaders: true,
    });
    expect(new URL(started.response.url).origin).toBe(issuer);
  });

  it("refuses an ID token the provider's keys did not sign, or made for another client", async () => {
    const forged = await oidcSignIn(new Jar(), { sub: "u-evil", email: "evil@acme.test", groups: ["SG-Admins"] }, { key: strangerKeys.privateKey });
    expect(forged.callback!.status).toBe(302);
    expect(errorOf(forged.callback!.location)).toBe("invalid_provider");
    expect(forged.callback!.session).toBe(false);
    const other = await oidcSignIn(new Jar(), { sub: "u-evil", email: "evil@acme.test", groups: ["SG-Admins"] }, { aud: "another-client" });
    expect(errorOf(other.callback!.location)).toBe("invalid_provider");
    expect(other.callback!.session).toBe(false);
    expect(await memberByEmail("evil@acme.test")).toBeUndefined();
  });

  it("uses up an invitation at the invited person's first SSO sign-in", async () => {
    const { createInvite, listInvites } = await import("@/lib/auth/invites");
    const made = await createInvite(db as never, A, { sessionKey: SESSION_KEY, baseUrl: base, sendMail: async (m) => void mails.push(m) }, admin, { email: "hoa@acme.test", role: "reader" });
    const r = await oidcSignIn(new Jar(), { sub: "u-hoa", email: "hoa@acme.test", name: "Hoa Le", groups: [] });
    expect(r.callback!.session).toBe(true);
    expect((await memberByEmail("hoa@acme.test"))!.status).toBe("active");
    expect((await listInvites(db as never)).find((i) => i.id === made.id)?.status).toBe("accepted");
    const accepted = await db.select().from(schema.auditLog).where(eq(schema.auditLog.action, "user.accept"));
    expect(accepted.filter((a) => a.target.startsWith("Hoa Le"))).toHaveLength(1);
  });

  it("with SSO required, refuses a member's password and lets an admin in with password and TOTP", async () => {
    const { createPasswordMember } = await import("@/lib/auth/accounts");
    const password = randomBytes(12).toString("base64url");
    await createPasswordMember(db as never, A, auth, { email: "minh@acme.test", name: "Minh", password, role: "author", emailVerified: true });
    const before = new Jar();
    expect((await passwordSignIn("minh@acme.test", password, before)).status).toBe(200);

    const { setSsoRequired, ssoRequired } = await import("@/lib/auth/sso-connections");
    await setSsoRequired(db as never, admin, true);
    expect(await ssoRequired(db as never)).toBe(true);
    // The member's session made before the rule is gone, and a new password sign-in is refused.
    expect(await auth.api.getSession({ headers: new Headers({ cookie: before.header }) })).toBeNull();
    const refused = await passwordSignIn("minh@acme.test", password);
    expect(refused.status).toBe(403);
    expect(refused.json.code).toBe("SSO_REQUIRED");
    expect(refused.session).toBe(false);

    // An admin signs in with the password, and is sent to set up TOTP before anything else.
    const jar = new Jar();
    const ok = await passwordSignIn(ADMIN_EMAIL, ADMIN_PASSWORD, jar);
    expect(ok.status).toBe(200);
    const signedIn = await auth.api.getSession({ headers: new Headers({ cookie: jar.header }) });
    const { resolveSignIn } = await import("@/lib/auth/resolve");
    const resolved = await resolveSignIn(db as never, A, signedIn!, { hubUrl: "https://hub.test", sessionKey: SESSION_KEY });
    expect(resolved?.kind).toBe("mfa-setup");

    // SSO still lets members in.
    const sso = await oidcSignIn(new Jar(), { sub: "u-100", email: "linh@acme.test", name: "Linh Pham", groups: ["design-leads"] });
    expect(sso.callback!.session).toBe(true);
    await setSsoRequired(db as never, admin, false);
  });

  describe("SAML 2.0", () => {
    it("tests a connection with a signed response, then signs a first person in with the roles of the group attribute", async () => {
      const { saveSaml, setConnectionEnabled } = await import("@/lib/auth/sso-connections");
      await expect(saveSaml(db as never, admin, { idpMetadata: "<EntityDescriptor/>" })).rejects.toMatchObject({ status: 400 });
      await saveSaml(db as never, admin, { idpMetadata: idpMetadata() });
      expect(await connection("saml")).toMatchObject({ issuer: IDP_ENTITY, enabled: false });

      expect((await send("/sign-in/sso", { json: { providerId: "saml", callbackURL: "/" }, jar: new Jar() })).json.code).toBe("SSO_DISABLED");
      const t = await samlStart(adminJar);
      const tested = await postSaml(adminJar, samlResponse({ inResponseTo: t.id, email: "tuan@acme.test", name: "Tuan Vo", groups: ["SG-Readers"] }), t.relayState);
      expect(tested.status).toBe(302);
      expect(errorOf(tested.location)).toBe("SSO_TEST_PASSED");
      expect(tested.session).toBe(false);
      expect((await connection("saml"))!.lastTest).toMatchObject({ ok: true, email: "tuan@acme.test", groups: ["SG-Readers"] });
      expect(await memberByEmail("tuan@acme.test")).toBeUndefined();

      await setConnectionEnabled(db as never, admin, "saml", true);
      const jar = new Jar();
      const s = await samlStart(jar);
      const r = await postSaml(jar, samlResponse({ inResponseTo: s.id, email: "tuan@acme.test", name: "Tuan Vo", groups: ["SG-Readers", "design-leads"] }), s.relayState);
      expect(r.status).toBe(302);
      expect(errorOf(r.location)).toBeNull();
      expect(r.session).toBe(true);
      const m = await memberByEmail("tuan@acme.test");
      // Reader and author from two groups: the higher role wins, and the space role comes with design-leads.
      expect(m).toMatchObject({ status: "active", workspaceRole: "author", displayName: "Tuan Vo" });
      const [sm] = await db.select().from(schema.spaceMembers).where(eq(schema.spaceMembers.memberId, m!.id));
      expect(sm).toMatchObject({ role: "team_lead", viaSso: true });
    });

    it("refuses a response changed after it was signed", async () => {
      const jar = new Jar();
      const s = await samlStart(jar);
      const signed = samlResponse({ inResponseTo: s.id, email: "mallory@acme.test", name: "Mallory", groups: ["SG-Readers"] });
      const tampered = signed.replace(">SG-Readers<", ">SG-Admins<");
      expect(tampered).not.toBe(signed);
      const r = await postSaml(jar, tampered, s.relayState);
      expect(r.status).toBe(302);
      expect(errorOf(r.location)).toBe("saml_error");
      expect(r.session).toBe(false);
      expect(await memberByEmail("mallory@acme.test")).toBeUndefined();
    });

    it("refuses a response signed by another key", async () => {
      const jar = new Jar();
      const s = await samlStart(jar);
      const realKey = samlKey;
      samlKey = strangerKeys.privateKey.export({ format: "pem", type: "pkcs8" }).toString();
      let forged: string;
      try {
        forged = samlResponse({ inResponseTo: s.id, email: "mallory@acme.test", name: "Mallory", groups: ["SG-Admins"] });
      } finally {
        samlKey = realKey;
      }
      const r = await postSaml(jar, forged, s.relayState);
      expect(errorOf(r.location)).toBe("saml_error");
      expect(r.session).toBe(false);
      expect(await memberByEmail("mallory@acme.test")).toBeUndefined();
    });

    it("refuses an assertion made for another audience", async () => {
      const jar = new Jar();
      const s = await samlStart(jar);
      const r = await postSaml(jar, samlResponse({ inResponseTo: s.id, email: "mallory@acme.test", name: "Mallory", groups: ["SG-Readers"], audience: "https://other-sp.example.com/saml" }), s.relayState);
      expect(r.status).toBe(302);
      expect(errorOf(r.location)).toBe("saml_error");
      expect(r.session).toBe(false);
      expect(await memberByEmail("mallory@acme.test")).toBeUndefined();
    });

    it("refuses an expired assertion", async () => {
      const jar = new Jar();
      const s = await samlStart(jar);
      const r = await postSaml(jar, samlResponse({ inResponseTo: s.id, email: "mallory@acme.test", name: "Mallory", groups: ["SG-Readers"], validFor: -30 }), s.relayState);
      expect(r.status).toBe(302);
      expect(errorOf(r.location)).toBe("saml_error");
      expect(r.session).toBe(false);
      expect(await memberByEmail("mallory@acme.test")).toBeUndefined();
    });

    it("refuses a signed response replayed, or one that answers no request of this sign-in", async () => {
      const jar = new Jar();
      const s = await samlStart(jar);
      const xml = samlResponse({ inResponseTo: s.id, email: "tuan@acme.test", name: "Tuan Vo", groups: ["SG-Readers"] });
      expect((await postSaml(jar, xml, s.relayState)).session).toBe(true);
      const replay = await postSaml(new Jar(), xml, s.relayState);
      expect(replay.session).toBe(false);
      const unasked = await samlStart(new Jar());
      const stray = await postSaml(new Jar(), samlResponse({ inResponseTo: "_never-asked", email: "tuan@acme.test", name: "Tuan Vo", groups: [] }), unasked.relayState);
      expect(stray.session).toBe(false);
    });
  });
});
