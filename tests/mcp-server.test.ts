import { randomBytes, randomUUID } from "node:crypto";
import { Client as McpClientSdk } from "@modelcontextprotocol/sdk/client/index.js";
import { UnauthorizedError, type OAuthClientProvider } from "@modelcontextprotocol/sdk/client/auth.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import type { OAuthClientInformationMixed, OAuthClientMetadata, OAuthTokens } from "@modelcontextprotocol/sdk/shared/auth.js";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Client as PgClient, Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import * as schema from "@/db/schema";
import type { AuditEntry } from "@/lib/access/store";
import type { KgNode } from "@/lib/kg/client";
import { DEFAULT_SETTINGS, LINK_TTL_SECONDS, readSettings, tokenHash, type McpSettings } from "@/lib/mcp/model";
import {
  authorizationServerMetadata,
  checkAuthorize,
  decide,
  metadataResponse,
  protectedResourceMetadata,
  register,
  resourceOf,
  revoke,
  token,
  type OAuthDeps,
} from "@/lib/mcp/oauth";
import { handleMcp, methodNotAllowed, type ServerDeps } from "@/lib/mcp/server";
import { dbStore, listConnections, revokeConnection, revokeMember, saveSettings, type McpClient, type McpCode, type McpConnection, type McpMember, type McpStore } from "@/lib/mcp/store";
import type { McpAsset, McpSpace, ToolBackend } from "@/lib/mcp/tools";

const ISSUER = "https://acme.creative.test";
const MCP_URL = `${ISSUER}/mcp`;
const REDIRECT = "http://127.0.0.1:33418/callback";

interface MemConnection extends McpConnection {
  accessHash: string;
  refreshHash: string;
}

function memStore(people: McpMember[]) {
  const members = new Map(people.map((m) => [m.id, m]));
  const clients = new Map<string, McpClient>();
  const codes = new Map<string, McpCode>();
  const connections: MemConnection[] = [];
  const audits: AuditEntry[] = [];
  let settings: McpSettings = DEFAULT_SETTINGS;
  const store: McpStore = {
    settings: async () => settings,
    member: async (id) => members.get(id) ?? null,
    addClient: async (c) => void clients.set(c.clientId, c),
    client: async (id) => clients.get(id) ?? null,
    addCode: async (c) => void codes.set(c.codeHash, c),
    takeCode: async (h) => {
      const c = codes.get(h) ?? null;
      codes.delete(h);
      return c;
    },
    addConnection: async (c) => {
      const id = randomUUID();
      connections.push({ ...c, id, clientName: clients.get(c.clientId)!.name, revokedAt: null });
      return id;
    },
    connectionByAccess: async (h) => connections.find((c) => c.accessHash === h) ?? null,
    connectionByRefresh: async (h) => connections.find((c) => c.refreshHash === h) ?? null,
    rotate: async (id, old, next) => {
      const c = connections.find((x) => x.id === id && x.refreshHash === old && !x.revokedAt);
      if (!c) return false;
      Object.assign(c, next);
      return true;
    },
    revoke: async (id, _by, at) => {
      const c = connections.find((x) => x.id === id);
      if (c && !c.revokedAt) c.revokedAt = at;
    },
    touch: async () => {},
    audit: async (e) => void audits.push(e),
  };
  return {
    store,
    members,
    connections,
    audits,
    setSettings: (s: unknown) => {
      settings = readSettings(s as never);
    },
    revokeAllOf: (memberId: string) => connections.filter((c) => c.memberId === memberId).forEach((c) => (c.revokedAt ??= new Date())),
  };
}

const label = (level: string | null) => (level ? { level } : null);
const GRAPH: KgNode[] = [
  { id: "doc:brand-voice", kind: "document", name: "Brand voice", label: label("public"), props: { summary: "Speak plainly and warmly.", uri: "https://drive.test/brand-voice" } },
  { id: "insight:q3-youth", kind: "insight", name: "Q3 youth insight", label: label("internal"), props: { text: "Young savers want instant feedback. Contact 123456789." } },
  { id: "doc:customer-list", kind: "document", name: "Customer list", label: label("customer"), props: { text: "CUSTOMER-ROW Nguyen 0901" } },
  { id: "doc:merger", kind: "document", name: "Merger memo", label: label("secret"), props: { text: "SECRET-ROW merger price" } },
  { id: "doc:board", kind: "document", name: "Board pack", label: label("confidential"), props: { text: "CONFIDENTIAL-ROW" } },
  { id: "doc:unlabelled", kind: "document", name: "Unlabelled", label: null, props: { text: "UNLABELLED-ROW" } },
  { id: "doc:locked", kind: "document", label: label("internal"), locked: true },
  { id: "doc:dlp", kind: "document", name: "Pricing sheet", label: label("internal"), props: { text: "BLOCKME pricing" } },
];

const SPACE: McpSpace = { id: "space-1", slug: "lumen", name: "Lumen", hubProject: "acme-kg" };

const day = 86_400_000;
const ASSETS: McpAsset[] = [
  { id: "a1", spaceId: "space-1", name: "Hero banner", contentType: "image/png", objectKey: "space-1/a1/hero.png", tags: ["hero", "tet"], licence: "Own", expiresAt: null, channels: ["social", "web"], regions: ["vn"] },
  { id: "a2", spaceId: "space-1", name: "Hero banner old", contentType: "image/png", objectKey: "space-1/a2/old.png", tags: ["hero"], licence: "Stock", expiresAt: new Date(Date.now() - day), channels: ["social"], regions: ["vn"] },
  { id: "a3", spaceId: "space-1", name: "Hero sketch", contentType: "image/png", objectKey: "space-1/a3/sketch.png", tags: ["hero"], licence: null, expiresAt: null, channels: [], regions: [] },
  { id: "a4", spaceId: "space-1", name: "Hero print", contentType: "image/png", objectKey: "space-1/a4/print.png", tags: ["hero"], licence: "Own", expiresAt: null, channels: ["print"], regions: ["vn"] },
];

function backend(): ToolBackend & { links: { key: string; seconds: number }[] } {
  const links: { key: string; seconds: number }[] = [];
  return {
    links,
    spaces: async () => [SPACE],
    graph: async () => ({
      search: async () => GRAPH,
      inspect: async (text) => ({
        mode: "redact",
        blocked: text.includes("BLOCKME"),
        text: text.replace(/\d{9}/g, "[REDACTED]"),
        findings: [],
      }),
    }),
    brain: async () => ({ banned: [{ term: "cheapest", reason: "no superlatives" }], standards: [] }),
    rules: async () => [
      {
        id: "r1",
        kind: "claim",
        subtype: "banned_claims",
        title: "No guaranteed returns",
        text: "Never promise guaranteed returns",
        scope: ["all"],
        onViolation: "block",
        status: "active",
        checks: [{ kind: "phrases_absent", label: "guaranteed returns", phrases: ["guaranteed returns"] }],
        assetIds: [],
      },
    ],
    assets: async () => ASSETS,
    link: async (key, seconds) => {
      links.push({ key, seconds });
      return `https://bucket.test/${key}?X-Amz-Expires=${seconds}`;
    },
    templates: async () => [
      { id: "t1", slug: "tet-social", version: 2, sop: null, teamSlug: null, purpose: "Tet greeting post", organizationContext: "Warm, family", promptDetail: "Three lines", reuseCount: 4, status: "approved", validFrom: null, validUntil: null },
      { id: "t2", slug: "draft-only", version: 1, sop: null, teamSlug: null, purpose: "Draft post", organizationContext: "x", promptDetail: "y", reuseCount: 9, status: "draft", validFrom: null, validUntil: null },
      { id: "t3", slug: "expired-post", version: 1, sop: null, teamSlug: null, purpose: "Old post", organizationContext: "x", promptDetail: "y", reuseCount: 9, status: "approved", validFrom: null, validUntil: new Date(Date.now() - day) },
    ],
  };
}

/** The organization's routes, served in-process to the SDK client's fetch. */
function app(store: McpStore, tools: ToolBackend = backend()) {
  const oauth: OAuthDeps = { store, issuer: ISSUER };
  const server: ServerDeps = { store, issuer: ISSUER, backend: () => tools };
  return async (input: string | URL | Request, init?: RequestInit): Promise<Response> => {
    const req = input instanceof Request ? input : new Request(input, init);
    const path = new URL(req.url).pathname;
    if (path === "/.well-known/oauth-protected-resource/mcp" || path === "/.well-known/oauth-protected-resource") return metadataResponse(protectedResourceMetadata(ISSUER));
    if (path === "/.well-known/oauth-authorization-server") return metadataResponse(authorizationServerMetadata(ISSUER));
    if (path === "/api/mcp/oauth/register" && req.method === "POST") return register(req, oauth);
    if (path === "/api/mcp/oauth/token" && req.method === "POST") return token(req, oauth);
    if (path === "/api/mcp/oauth/revoke" && req.method === "POST") return revoke(req, oauth);
    if (path === "/mcp") return req.method === "POST" ? handleMcp(req, server) : methodNotAllowed();
    return new Response("Not found", { status: 404 });
  };
}

/** An assistant (the SDK's OAuth client) and the browser of the person it acts for, signed in as `member`. */
class Assistant implements OAuthClientProvider {
  info?: OAuthClientInformationMixed;
  saved?: OAuthTokens;
  verifier = "";
  code: string | null = null;
  denied: string | null = null;
  constructor(
    private readonly oauth: OAuthDeps,
    private readonly person: () => McpMember,
    private readonly allow = true,
  ) {}
  get redirectUrl() {
    return REDIRECT;
  }
  get clientMetadata(): OAuthClientMetadata {
    return { client_name: "Claude Desktop", redirect_uris: [REDIRECT], grant_types: ["authorization_code", "refresh_token"], response_types: ["code"], token_endpoint_auth_method: "none" };
  }
  clientInformation() {
    return this.info;
  }
  saveClientInformation(i: OAuthClientInformationMixed) {
    this.info = i;
  }
  tokens() {
    return this.saved;
  }
  saveTokens(t: OAuthTokens) {
    this.saved = t;
  }
  saveCodeVerifier(v: string) {
    this.verifier = v;
  }
  codeVerifier() {
    return this.verifier;
  }
  async redirectToAuthorization(url: URL) {
    expect(`${url.origin}${url.pathname}`).toBe(`${ISSUER}/api/mcp/oauth/authorize`);
    const checked = await checkAuthorize(url.searchParams, this.oauth);
    expect(checked.ok).toBe(true);
    const back = await decide(url.searchParams, this.person(), this.allow, this.oauth);
    expect(back.status).toBe(303);
    const to = new URL(back.headers.get("location")!);
    expect(`${to.origin}${to.pathname}`).toBe(REDIRECT);
    expect(to.searchParams.get("state")).toBe(url.searchParams.get("state"));
    this.code = to.searchParams.get("code");
    this.denied = to.searchParams.get("error");
  }
}

async function connect(store: McpStore, person: () => McpMember, tools?: ToolBackend) {
  const fetch = app(store, tools);
  const assistant = new Assistant({ store, issuer: ISSUER }, person);
  const first = new StreamableHTTPClientTransport(new URL(MCP_URL), { authProvider: assistant, fetch });
  await expect(new McpClientSdk({ name: "test-assistant", version: "1.0.0" }).connect(first)).rejects.toBeInstanceOf(UnauthorizedError);
  expect(assistant.code).toMatch(/^cwm_code_/);
  await first.finishAuth(assistant.code!);
  const client = new McpClientSdk({ name: "test-assistant", version: "1.0.0" });
  await client.connect(new StreamableHTTPClientTransport(new URL(MCP_URL), { authProvider: assistant, fetch }));
  return { client, assistant, fetch };
}

const textOf = (r: unknown) => ((r as { content: { type: string; text: string }[] }).content[0]?.text ?? "");

const MAI: McpMember = { id: "11111111-1111-4111-8111-111111111111", login: "mai_cw", name: "Mai Tran", status: "active" };
const LAN: McpMember = { id: "22222222-2222-4222-8222-222222222222", login: "lan_cw", name: "Lan Pham", status: "active" };

describe("MCP server with OAuth 2.1", () => {
  it("serves the protected resource and authorization server metadata the MCP spec asks for", async () => {
    const fetch = app(memStore([MAI]).store);
    const prm = await (await fetch(`${ISSUER}/.well-known/oauth-protected-resource/mcp`)).json();
    expect(prm).toMatchObject({ resource: MCP_URL, authorization_servers: [ISSUER] });
    const as = await (await fetch(`${ISSUER}/.well-known/oauth-authorization-server`)).json();
    expect(as).toMatchObject({
      issuer: ISSUER,
      registration_endpoint: `${ISSUER}/api/mcp/oauth/register`,
      code_challenge_methods_supported: ["S256"],
      grant_types_supported: ["authorization_code", "refresh_token"],
      token_endpoint_auth_methods_supported: ["none"],
    });
    const anon = await fetch(MCP_URL, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "ping" }) });
    expect(anon.status).toBe(401);
    expect(anon.headers.get("www-authenticate")).toContain(`resource_metadata="${ISSUER}/.well-known/oauth-protected-resource/mcp"`);
  });

  it("runs the full OAuth flow with an MCP client: registration, PKCE, consent, token, then the tools", async () => {
    const mem = memStore([MAI]);
    const { client, assistant } = await connect(mem.store, () => MAI);
    expect(assistant.info?.client_id).toMatch(/^mcp_/);
    expect(assistant.saved?.access_token).toMatch(/^cwm_at_/);
    expect(assistant.saved?.refresh_token).toMatch(/^cwm_rt_/);
    expect(mem.connections[0]!.accessHash).toBe(tokenHash(assistant.saved!.access_token));
    expect(JSON.stringify(mem.connections)).not.toContain(assistant.saved!.access_token);
    const { tools } = await client.listTools();
    expect(tools.map((t) => t.name).sort()).toEqual(["ask_knowledge", "check_content", "find_assets", "find_templates"]);
    const answer = await client.callTool({ name: "ask_knowledge", arguments: { question: "How do young savers feel?" } });
    expect(answer.isError).toBe(false);
    expect(textOf(answer)).toContain("Brand voice");
    expect(textOf(answer)).toContain("https://drive.test/brand-voice");
    expect(textOf(answer)).toContain("Q3 youth insight");
    expect(textOf(answer)).toContain("[REDACTED]");
    expect(mem.audits.map((a) => a.action)).toEqual(["mcp.connect", "mcp.tool"]);
    expect(mem.audits[1]).toMatchObject({ category: "mcp", target: "ask_knowledge", actor: { login: "mai_cw" }, result: "warn", detail: { client: "Claude Desktop", withheld: 6 } });
    await client.close();
  });

  it("never returns customer, secret, unknown or unlabelled data, whatever the settings say", async () => {
    const mem = memStore([MAI]);
    mem.setSettings({ tools: ["ask_knowledge"], maxLevel: "secret" });
    const { client } = await connect(mem.store, () => MAI);
    const text = textOf(await client.callTool({ name: "ask_knowledge", arguments: { question: "everything" } }));
    for (const leak of ["CUSTOMER-ROW", "SECRET-ROW", "CONFIDENTIAL-ROW", "UNLABELLED-ROW", "BLOCKME", "123456789"]) expect(text).not.toContain(leak);
    expect(text).toContain("Brand voice");
    expect(text).not.toContain("Q3 youth insight");
    mem.setSettings({ tools: ["ask_knowledge"], maxLevel: "internal" });
    const internal = await client.callTool({ name: "ask_knowledge", arguments: { question: "everything" } });
    expect(textOf(internal)).toContain("Q3 youth insight");
    for (const leak of ["CUSTOMER-ROW", "SECRET-ROW", "CONFIDENTIAL-ROW", "UNLABELLED-ROW"]) expect(JSON.stringify(internal)).not.toContain(leak);
    await client.close();
  });

  it("opens only the tools the admin chose, and keeps workspace data back at the public level", async () => {
    const mem = memStore([MAI]);
    mem.setSettings({ tools: ["ask_knowledge", "find_assets"], maxLevel: "public" });
    const { client } = await connect(mem.store, () => MAI);
    expect((await client.listTools()).tools.map((t) => t.name)).toEqual(["ask_knowledge", "find_assets"]);
    await expect(client.callTool({ name: "check_content", arguments: { text: "hello" } })).rejects.toThrow(/unknown tool/);
    expect(mem.audits.at(-1)).toMatchObject({ action: "mcp.tool", target: "check_content", result: "bad" });
    const assets = await client.callTool({ name: "find_assets", arguments: { query: "hero" } });
    expect(assets.isError).toBe(true);
    expect(mem.audits.at(-1)).toMatchObject({ target: "find_assets", result: "bad" });
    await client.close();
  });

  it("checks content against the brand brain and the active rules", async () => {
    const mem = memStore([MAI]);
    const { client } = await connect(mem.store, () => MAI);
    const bad = await client.callTool({ name: "check_content", arguments: { text: "The cheapest loan with guaranteed returns." } });
    expect(bad.structuredContent).toMatchObject({ space: "lumen", passed: false, banned: [{ term: "cheapest", count: 1 }], rules: [{ title: "No guaranteed returns", outcome: "block" }] });
    const good = await client.callTool({ name: "check_content", arguments: { text: "A loan that fits your family." } });
    expect(good.structuredContent).toMatchObject({ passed: true });
    const unknown = await client.callTool({ name: "check_content", arguments: { text: "x", space: "someone-elses" } });
    expect(unknown.isError).toBe(true);
    await client.close();
  });

  it("finds approved assets only, with download links that expire in minutes", async () => {
    const mem = memStore([MAI]);
    const tools = backend();
    const { client } = await connect(mem.store, () => MAI, tools);
    const found = await client.callTool({ name: "find_assets", arguments: { query: "hero", channel: "social" } });
    const items = (found.structuredContent as { assets: { id: string; url: string; urlExpiresIn: number }[] }).assets;
    expect(items.map((a) => a.id)).toEqual(["a1"]);
    expect(items[0]!.urlExpiresIn).toBe(LINK_TTL_SECONDS);
    expect(tools.links).toEqual([{ key: "space-1/a1/hero.png", seconds: LINK_TTL_SECONDS }]);
    expect(LINK_TTL_SECONDS).toBeLessThanOrEqual(900);
    await client.close();
  });

  it("finds approved P.O.P templates inside their window, the most reused first", async () => {
    const mem = memStore([MAI]);
    const { client } = await connect(mem.store, () => MAI);
    const found = await client.callTool({ name: "find_templates", arguments: {} });
    const list = (found.structuredContent as { templates: { slug: string; prompt: string }[] }).templates;
    expect(list.map((t) => t.slug)).toEqual(["tet-social"]);
    expect(list[0]!.prompt).toContain("Purpose: Tet greeting post");
    await client.close();
  });

  it("stops a revoked connection at its next call, and leaves the person's other connections open", async () => {
    const mem = memStore([MAI]);
    const one = await connect(mem.store, () => MAI);
    const two = await connect(mem.store, () => MAI);
    await one.client.ping();
    await mem.store.revoke(mem.connections[0]!.id, "an-admin", new Date());
    await expect(one.client.ping()).rejects.toThrow();
    await two.client.ping();
    const refreshed = await one.fetch(`${ISSUER}/api/mcp/oauth/token`, {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ grant_type: "refresh_token", refresh_token: one.assistant.saved!.refresh_token!, client_id: one.assistant.info!.client_id }),
    });
    expect(refreshed.status).toBe(400);
    await two.client.close();
  });

  it("stops every connection of a person at once, and a deactivated person's too", async () => {
    const mem = memStore([MAI, LAN]);
    const mai1 = await connect(mem.store, () => MAI);
    const mai2 = await connect(mem.store, () => MAI);
    const lan = await connect(mem.store, () => LAN);
    mem.revokeAllOf(MAI.id);
    await expect(mai1.client.ping()).rejects.toThrow();
    await expect(mai2.client.ping()).rejects.toThrow();
    await lan.client.ping();
    mem.members.set(LAN.id, { ...LAN, status: "deactivated" });
    await expect(lan.client.ping()).rejects.toThrow();
  });

  it("refuses a wrong PKCE verifier, a reused code, an unregistered redirect URI, and rotates refresh tokens", async () => {
    const mem = memStore([MAI]);
    const oauth: OAuthDeps = { store: mem.store, issuer: ISSUER };
    const fetch = app(mem.store);
    const reg = await (await fetch(`${ISSUER}/api/mcp/oauth/register`, { method: "POST", body: JSON.stringify({ client_name: "Copilot Studio", redirect_uris: ["https://copilot.test/cb"] }) })).json();
    const verifier = randomBytes(32).toString("base64url");
    const { createHash } = await import("node:crypto");
    const challenge = createHash("sha256").update(verifier).digest("base64url");
    const params = new URLSearchParams({ response_type: "code", client_id: reg.client_id, redirect_uri: "https://copilot.test/cb", code_challenge: challenge, code_challenge_method: "S256", state: "s1", resource: MCP_URL });
    const evil = new URLSearchParams(params);
    evil.set("redirect_uri", "https://evil.test/cb");
    const refused = await checkAuthorize(evil, oauth);
    expect(refused.ok).toBe(false);
    expect(!refused.ok && refused.response.status).toBe(400);
    const plain = new URLSearchParams(params);
    plain.set("code_challenge_method", "plain");
    const back = await checkAuthorize(plain, oauth);
    expect(!back.ok && back.response.headers.get("location")).toContain("error=invalid_request");
    const denied = await decide(params, MAI, false, oauth);
    expect(denied.headers.get("location")).toContain("error=access_denied");
    const code = new URL((await decide(params, MAI, true, oauth)).headers.get("location")!).searchParams.get("code")!;
    const exchange = (v: string) =>
      fetch(`${ISSUER}/api/mcp/oauth/token`, {
        method: "POST",
        headers: { "content-type": "application/x-www-form-urlencoded" },
        body: new URLSearchParams({ grant_type: "authorization_code", code, code_verifier: v, client_id: reg.client_id, redirect_uri: "https://copilot.test/cb", resource: MCP_URL }),
      });
    expect((await exchange(randomBytes(32).toString("base64url"))).status).toBe(400);
    const code2 = new URL((await decide(params, MAI, true, oauth)).headers.get("location")!).searchParams.get("code")!;
    const ok = await fetch(`${ISSUER}/api/mcp/oauth/token`, {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ grant_type: "authorization_code", code: code2, code_verifier: verifier, client_id: reg.client_id, redirect_uri: "https://copilot.test/cb", resource: MCP_URL }),
    });
    expect(ok.status).toBe(200);
    const first = await ok.json();
    const again = await fetch(`${ISSUER}/api/mcp/oauth/token`, {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ grant_type: "authorization_code", code: code2, code_verifier: verifier, client_id: reg.client_id }),
    });
    expect((await again.json()).error).toBe("invalid_grant");
    const refresh = (rt: string) =>
      fetch(`${ISSUER}/api/mcp/oauth/token`, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" }, body: new URLSearchParams({ grant_type: "refresh_token", refresh_token: rt, client_id: reg.client_id }) });
    const second = await (await refresh(first.refresh_token)).json();
    expect(second.access_token).toMatch(/^cwm_at_/);
    expect((await refresh(first.refresh_token)).status).toBe(400);
    const call = (at: string) => fetch(MCP_URL, { method: "POST", headers: { "content-type": "application/json", authorization: `Bearer ${at}` }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "ping" }) });
    expect((await call(first.access_token)).status).toBe(401);
    expect((await call(second.access_token)).status).toBe(200);
    await fetch(`${ISSUER}/api/mcp/oauth/revoke`, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" }, body: new URLSearchParams({ token: second.refresh_token }) });
    expect((await call(second.access_token)).status).toBe(401);
    expect(mem.audits.map((a) => a.action)).toEqual(["mcp.connect", "mcp.revoke"]);
  });
});

const PG = process.env.TEST_DATABASE_URL;

describe.skipIf(!PG)("MCP server on PostgreSQL (TEST_DATABASE_URL)", () => {
  const name = `cw_test_mcp_${randomBytes(3).toString("hex")}`;
  const url = () => {
    const u = new URL(PG!);
    u.pathname = `/${name}`;
    return u.toString();
  };
  let pool: Pool;
  type Db = ReturnType<typeof drizzle<typeof schema>>;
  let db: Db;
  const admin = { login: "an-admin_cw", name: "An Admin" };
  const pg = async (fn: (c: PgClient) => Promise<unknown>) => {
    const c = new PgClient({ connectionString: PG });
    await c.connect();
    try {
      await fn(c);
    } finally {
      await c.end();
    }
  };
  const person = async (login: string) => {
    const [m] = await db.select({ id: schema.members.id, login: schema.members.hubLogin, name: schema.members.displayName, status: schema.members.status }).from(schema.members).where(eq(schema.members.hubLogin, login));
    return m!;
  };

  beforeAll(async () => {
    await pg((c) => c.query(`CREATE DATABASE ${c.escapeIdentifier(name)}`));
    pool = new Pool({ connectionString: url(), max: 3 });
    await migrate(drizzle(pool, { schema }), { migrationsFolder: "drizzle" });
    db = drizzle(pool, { schema });
    await db.insert(schema.members).values([
      { hubLogin: "mai_cw", displayName: "Mai Tran" },
      { hubLogin: "lan_cw", displayName: "Lan Pham" },
    ]);
  }, 120_000);

  afterAll(async () => {
    await pool?.end();
    await pg((c) => c.query(`DROP DATABASE IF EXISTS ${c.escapeIdentifier(name)} WITH (FORCE)`));
  }, 60_000);

  it("keeps the flow, the settings, the revocations and the audit rows in the organization's database", async () => {
    const store = dbStore(db as never);
    const mai = await person("mai_cw");
    const lan = await person("lan_cw");
    const a = await connect(store, () => mai);
    const b = await connect(store, () => mai);
    const c = await connect(store, () => lan);
    await saveSettings(db as never, admin, { tools: ["ask_knowledge", "find_templates"], maxLevel: "internal" });
    expect((await a.client.listTools()).tools.map((t) => t.name)).toEqual(["ask_knowledge", "find_templates"]);
    const answer = textOf(await a.client.callTool({ name: "ask_knowledge", arguments: { question: "q" } }));
    expect(answer).not.toContain("SECRET-ROW");
    expect(resourceOf(ISSUER)).toBe(MCP_URL);
    const live = await listConnections(db as never);
    expect(live).toHaveLength(3);
    expect(live.every((x) => x.revokedAt === null && x.client === "Claude Desktop")).toBe(true);
    const aId = (await store.connectionByAccess(tokenHash(a.assistant.saved!.access_token)))!.id;
    expect(await revokeConnection(db as never, admin, aId)).toBe(true);
    await expect(a.client.ping()).rejects.toThrow();
    await b.client.ping();
    expect(await revokeMember(db as never, admin, "mai_cw")).toBe(1);
    await expect(b.client.ping()).rejects.toThrow();
    await c.client.ping();
    await db.update(schema.members).set({ status: "deactivated" }).where(eq(schema.members.hubLogin, "lan_cw"));
    await expect(c.client.ping()).rejects.toThrow();
    const rows = await db.select().from(schema.auditLog).where(eq(schema.auditLog.category, "mcp"));
    expect(rows.map((r) => r.action).sort()).toEqual(["mcp.connect", "mcp.connect", "mcp.connect", "mcp.revoke", "mcp.revoke_all", "mcp.settings", "mcp.tool"].sort());
    expect(rows.find((r) => r.action === "mcp.tool" && r.target === "ask_knowledge")).toMatchObject({ actorLogin: "mai_cw", result: "warn" });
  });
});
