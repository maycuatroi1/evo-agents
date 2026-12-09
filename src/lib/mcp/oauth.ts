import { randomUUID } from "node:crypto";
import { ACCESS_TTL_MS, CODE_TTL_MS, MCP_TOOLS, REFRESH_TTL_MS, newToken, pkceMatches, redirectUriAllowed, tokenHash } from "./model";
import type { McpClient, McpMember, McpStore, TokenPair } from "./store";

// The OAuth 2.1 authorization server of the organization's MCP server, as the MCP authorization spec asks: protected
// resource metadata (RFC 9728), authorization server metadata (RFC 8414), dynamic client registration (RFC 7591) for
// public clients, the authorization code grant with PKCE S256 only, refresh tokens that rotate at each use, and
// revocation (RFC 7009). The person behind a code is whoever is signed in on the organization's subdomain, by the
// organization's own sign-in (password, Google, SSO): this server never sees a password.

export interface OAuthDeps {
  store: McpStore;
  /** The organization's subdomain, https://<org>.<root>: the issuer, and the base of every endpoint. */
  issuer: string;
  now?: () => number;
}

export const MCP_PATH = "/mcp";
export const AUTHORIZE_PATH = "/api/mcp/oauth/authorize";
export const CONSENT_PATH = "/mcp/authorize";

export const resourceOf = (issuer: string) => `${issuer}${MCP_PATH}`;
export const resourceMetadataUrl = (issuer: string) => `${issuer}/.well-known/oauth-protected-resource${MCP_PATH}`;

export const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
  "Access-Control-Allow-Headers": "Authorization, Content-Type, Accept, Mcp-Protocol-Version, Mcp-Session-Id, Last-Event-ID",
  "Access-Control-Expose-Headers": "WWW-Authenticate, Mcp-Session-Id",
};

const json = (body: unknown, status = 200, extra: Record<string, string> = {}) =>
  Response.json(body, { status, headers: { ...CORS_HEADERS, "Cache-Control": "no-store", ...extra } });

const oauthError = (error: string, description: string, status = 400) => json({ error, error_description: description }, status);

export function protectedResourceMetadata(issuer: string) {
  return {
    resource: resourceOf(issuer),
    authorization_servers: [issuer],
    bearer_methods_supported: ["header"],
    scopes_supported: ["mcp"],
    resource_name: "Creative Workspace",
  };
}

export function authorizationServerMetadata(issuer: string) {
  return {
    issuer,
    authorization_endpoint: `${issuer}${AUTHORIZE_PATH}`,
    token_endpoint: `${issuer}/api/mcp/oauth/token`,
    registration_endpoint: `${issuer}/api/mcp/oauth/register`,
    revocation_endpoint: `${issuer}/api/mcp/oauth/revoke`,
    response_types_supported: ["code"],
    grant_types_supported: ["authorization_code", "refresh_token"],
    code_challenge_methods_supported: ["S256"],
    token_endpoint_auth_methods_supported: ["none"],
    revocation_endpoint_auth_methods_supported: ["none"],
    scopes_supported: ["mcp"],
  };
}

export async function register(req: Request, deps: OAuthDeps): Promise<Response> {
  const body = (await req.json().catch(() => null)) as Record<string, unknown> | null;
  if (!body || typeof body !== "object") return oauthError("invalid_client_metadata", "the body is not a JSON object");
  const uris = body.redirect_uris;
  if (!Array.isArray(uris) || uris.length === 0 || uris.length > 10 || !uris.every(redirectUriAllowed)) {
    return oauthError("invalid_redirect_uri", "redirect_uris must list 1 to 10 https, loopback or app-scheme URIs without a fragment");
  }
  const method = body.token_endpoint_auth_method ?? "none";
  if (method !== "none") return oauthError("invalid_client_metadata", "only public clients (token_endpoint_auth_method none) are accepted");
  const grants = Array.isArray(body.grant_types) ? body.grant_types : ["authorization_code"];
  if (!grants.every((g) => g === "authorization_code" || g === "refresh_token")) {
    return oauthError("invalid_client_metadata", "grant_types may be authorization_code and refresh_token only");
  }
  const name = typeof body.client_name === "string" && body.client_name.trim() ? body.client_name.trim().slice(0, 100) : "MCP client";
  const client: McpClient = { clientId: `mcp_${randomUUID()}`, name, redirectUris: uris as string[] };
  await deps.store.addClient(client);
  return json(
    {
      client_id: client.clientId,
      client_id_issued_at: Math.floor((deps.now?.() ?? Date.now()) / 1000),
      client_name: client.name,
      redirect_uris: client.redirectUris,
      grant_types: ["authorization_code", "refresh_token"],
      response_types: ["code"],
      token_endpoint_auth_method: "none",
      scope: "mcp",
    },
    201,
  );
}

export interface AuthorizeRequest {
  client: McpClient;
  redirectUri: string;
  codeChallenge: string;
  state: string | null;
  resource: string;
}

export type Checked = { ok: true; request: AuthorizeRequest } | { ok: false; response: Response };

const AUTHORIZE_PARAMS = ["response_type", "client_id", "redirect_uri", "code_challenge", "code_challenge_method", "state", "scope", "resource"] as const;

/** The authorization request's parameters alone, as the consent form carries them back. */
export function authorizeParams(from: URLSearchParams): URLSearchParams {
  const out = new URLSearchParams();
  for (const k of AUTHORIZE_PARAMS) {
    const v = from.get(k);
    if (v !== null) out.set(k, v);
  }
  return out;
}

function redirectWith(uri: string, params: Record<string, string | null>): Response {
  const u = new URL(uri);
  for (const [k, v] of Object.entries(params)) if (v !== null) u.searchParams.set(k, v);
  return new Response(null, { status: 303, headers: { Location: u.toString(), "Cache-Control": "no-store" } });
}

/** An authorization request checked as RFC 6749 and the MCP spec say: a client or redirect URI that is wrong gets an
 * error page, never a redirect; anything else wrong goes back to the client's redirect URI as an error. */
export async function checkAuthorize(params: URLSearchParams, deps: OAuthDeps): Promise<Checked> {
  const page = (msg: string) => ({ ok: false as const, response: new Response(msg, { status: 400, headers: { "Content-Type": "text/plain; charset=utf-8" } }) });
  const clientId = params.get("client_id");
  const client = clientId ? await deps.store.client(clientId) : null;
  if (!client) return page("Unknown client_id: the assistant must register first.");
  const redirectUri = params.get("redirect_uri") ?? (client.redirectUris.length === 1 ? client.redirectUris[0]! : null);
  if (!redirectUri || !client.redirectUris.includes(redirectUri)) return page("The redirect_uri is not one the client registered.");
  const state = params.get("state");
  const back = (error: string, description: string) => ({ ok: false as const, response: redirectWith(redirectUri, { error, error_description: description, state }) });
  if (params.get("response_type") !== "code") return back("unsupported_response_type", "response_type must be code");
  const challenge = params.get("code_challenge");
  if (!challenge || !/^[A-Za-z0-9_-]{43}$/.test(challenge)) return back("invalid_request", "a PKCE code_challenge is required");
  if (params.get("code_challenge_method") !== "S256") return back("invalid_request", "code_challenge_method must be S256");
  const resource = params.get("resource") ?? resourceOf(deps.issuer);
  if (resource.replace(/\/+$/, "") !== resourceOf(deps.issuer)) return back("invalid_target", "the resource is not this organization's MCP server");
  return { ok: true, request: { client, redirectUri, codeChallenge: challenge, state, resource: resourceOf(deps.issuer) } };
}

/** The person's answer on the consent screen: a code for the client on allow, access_denied otherwise. */
export async function decide(params: URLSearchParams, member: McpMember, allow: boolean, deps: OAuthDeps): Promise<Response> {
  const checked = await checkAuthorize(params, deps);
  if (!checked.ok) return checked.response;
  const { request } = checked;
  if (!allow || member.status !== "active") return redirectWith(request.redirectUri, { error: "access_denied", state: request.state });
  const code = newToken("cwm_code");
  await deps.store.addCode({
    codeHash: tokenHash(code),
    clientId: request.client.clientId,
    memberId: member.id,
    redirectUri: request.redirectUri,
    codeChallenge: request.codeChallenge,
    resource: request.resource,
    expiresAt: new Date((deps.now?.() ?? Date.now()) + CODE_TTL_MS),
  });
  return redirectWith(request.redirectUri, { code, state: request.state, iss: deps.issuer });
}

function tokens(now: number): { access: string; refresh: string; pair: TokenPair } {
  const access = newToken("cwm_at");
  const refresh = newToken("cwm_rt");
  return {
    access,
    refresh,
    pair: {
      accessHash: tokenHash(access),
      accessExpiresAt: new Date(now + ACCESS_TTL_MS),
      refreshHash: tokenHash(refresh),
      refreshExpiresAt: new Date(now + REFRESH_TTL_MS),
    },
  };
}

const issued = (t: { access: string; refresh: string }) =>
  json({ access_token: t.access, token_type: "Bearer", expires_in: ACCESS_TTL_MS / 1000, refresh_token: t.refresh, scope: "mcp" });

async function formOf(req: Request): Promise<URLSearchParams | null> {
  const type = req.headers.get("content-type") ?? "";
  if (type.includes("application/x-www-form-urlencoded")) return new URLSearchParams(await req.text());
  if (type.includes("application/json")) {
    const b = (await req.json().catch(() => null)) as Record<string, unknown> | null;
    if (!b || typeof b !== "object") return null;
    return new URLSearchParams(Object.entries(b).filter((e): e is [string, string] => typeof e[1] === "string"));
  }
  return null;
}

export async function token(req: Request, deps: OAuthDeps): Promise<Response> {
  const form = await formOf(req);
  if (!form) return oauthError("invalid_request", "send the parameters as application/x-www-form-urlencoded");
  const now = deps.now?.() ?? Date.now();
  const clientId = form.get("client_id");
  const grant = form.get("grant_type");
  if (grant === "authorization_code") {
    const code = form.get("code");
    const verifier = form.get("code_verifier");
    if (!code || !verifier) return oauthError("invalid_request", "code and code_verifier are required");
    const held = await deps.store.takeCode(tokenHash(code));
    if (!held || held.expiresAt.getTime() <= now) return oauthError("invalid_grant", "the code is unknown, used or expired");
    if (clientId !== held.clientId) return oauthError("invalid_grant", "the code was issued to another client");
    if (form.get("redirect_uri") !== null && form.get("redirect_uri") !== held.redirectUri) return oauthError("invalid_grant", "redirect_uri does not match");
    const resource = form.get("resource");
    if (resource !== null && resource.replace(/\/+$/, "") !== held.resource) return oauthError("invalid_target", "the resource does not match the code's");
    if (!pkceMatches(verifier, held.codeChallenge)) return oauthError("invalid_grant", "the code_verifier does not match the challenge");
    const member = await deps.store.member(held.memberId);
    if (!member || member.status !== "active") return oauthError("invalid_grant", "the person is no longer active");
    const t = tokens(now);
    const id = await deps.store.addConnection({ clientId: held.clientId, memberId: held.memberId, resource: held.resource, ...t.pair });
    const client = await deps.store.client(held.clientId);
    await deps.store.audit({
      actor: { login: member.login, name: member.name },
      category: "mcp",
      action: "mcp.connect",
      target: client?.name ?? held.clientId,
      result: "ok",
      detail: { connection: id, client: held.clientId, tools: [...MCP_TOOLS] },
    });
    return issued(t);
  }
  if (grant === "refresh_token") {
    const refresh = form.get("refresh_token");
    if (!refresh) return oauthError("invalid_request", "refresh_token is required");
    const hash = tokenHash(refresh);
    const c = await deps.store.connectionByRefresh(hash);
    if (!c || c.revokedAt || c.refreshExpiresAt.getTime() <= now) return oauthError("invalid_grant", "the refresh token is unknown, revoked or expired");
    if (clientId !== null && clientId !== c.clientId) return oauthError("invalid_grant", "the refresh token was issued to another client");
    const member = await deps.store.member(c.memberId);
    if (!member || member.status !== "active") return oauthError("invalid_grant", "the person is no longer active");
    const t = tokens(now);
    if (!(await deps.store.rotate(c.id, hash, t.pair))) return oauthError("invalid_grant", "the refresh token was already used");
    return issued(t);
  }
  return oauthError("unsupported_grant_type", "grant_type must be authorization_code or refresh_token");
}

/** RFC 7009: the connection behind either token ends; an unknown token is answered the same, as the RFC asks. */
export async function revoke(req: Request, deps: OAuthDeps): Promise<Response> {
  const form = await formOf(req);
  const t = form?.get("token");
  if (!t) return oauthError("invalid_request", "token is required");
  const hash = tokenHash(t);
  const c = (await deps.store.connectionByAccess(hash)) ?? (await deps.store.connectionByRefresh(hash));
  if (c && !c.revokedAt) {
    const member = await deps.store.member(c.memberId);
    await deps.store.revoke(c.id, member?.login ?? "client", new Date(deps.now?.() ?? Date.now()));
    await deps.store.audit({
      actor: { login: member?.login ?? "client", name: member?.name ?? c.clientName },
      category: "mcp",
      action: "mcp.revoke",
      target: `connection ${c.id}`,
      result: "ok",
      detail: { connection: c.id, client: c.clientId, by: "client" },
    });
  }
  return new Response(null, { status: 200, headers: CORS_HEADERS });
}

export const preflight = () => new Response(null, { status: 204, headers: { ...CORS_HEADERS, "Access-Control-Max-Age": "86400" } });

export const metadataResponse = (body: unknown) => json(body, 200, { "Cache-Control": "public, max-age=300" });

/** Holds an authorization request across the organization's sign-in, which always lands on the home page. */
export const RETURN_COOKIE = "cw_mcp_return";
export const RETURN_COOKIE_SECONDS = 15 * 60;
