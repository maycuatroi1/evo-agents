import { CORS_HEADERS, resourceMetadataUrl, resourceOf } from "./oauth";
import { TOOL_SPECS, isMcpTool, negotiateVersion, tokenHash } from "./model";
import type { McpConnection, McpMember, McpStore } from "./store";
import { runTool, type ToolBackend } from "./tools";

// The MCP endpoint: Streamable HTTP with plain JSON answers (no server-sent stream, no session), which the transport
// allows. Every request carries a bearer token that is checked again at each call, against the connection's row and
// its person, so revoking a connection or deactivating the person closes it from the next call on.

export interface ServerDeps {
  store: McpStore;
  issuer: string;
  /** The tools' reads, as the connection's person. */
  backend: (c: McpConnection, member: McpMember) => ToolBackend;
  now?: () => number;
}

const SERVER_INFO = { name: "creative-workspace", title: "Creative Workspace", version: "1.0.0" };

type Rpc = { jsonrpc?: unknown; id?: unknown; method?: unknown; params?: unknown };
type Reply = Record<string, unknown> | null;

const result = (id: unknown, r: unknown): Reply => ({ jsonrpc: "2.0", id, result: r });
const error = (id: unknown, code: number, message: string): Reply => ({ jsonrpc: "2.0", id: id ?? null, error: { code, message } });

function unauthorized(issuer: string, why: string | null): Response {
  const params = [`resource_metadata="${resourceMetadataUrl(issuer)}"`, ...(why ? ['error="invalid_token"', `error_description="${why}"`] : [])];
  return Response.json(
    { error: why ? "invalid_token" : "unauthorized", error_description: why ?? "sign in through the organization's OAuth server" },
    { status: 401, headers: { ...CORS_HEADERS, "WWW-Authenticate": `Bearer ${params.join(", ")}` } },
  );
}

/** The connection and person behind the request's bearer token, or why there is none. */
async function authenticate(req: Request, deps: ServerDeps): Promise<{ connection: McpConnection; member: McpMember } | { why: string | null }> {
  const header = req.headers.get("authorization") ?? "";
  const m = /^Bearer\s+(\S+)$/i.exec(header);
  if (!m) return { why: null };
  const now = deps.now?.() ?? Date.now();
  const connection = await deps.store.connectionByAccess(tokenHash(m[1]!));
  if (!connection) return { why: "unknown token" };
  if (connection.revokedAt) return { why: "the connection was revoked" };
  if (connection.accessExpiresAt.getTime() <= now) return { why: "the token expired" };
  if (connection.resource !== resourceOf(deps.issuer)) return { why: "the token is for another resource" };
  const member = await deps.store.member(connection.memberId);
  if (!member || member.status !== "active") return { why: "the person is no longer active" };
  return { connection, member };
}

export async function handleMcp(req: Request, deps: ServerDeps): Promise<Response> {
  const auth = await authenticate(req, deps);
  if (!("connection" in auth)) return unauthorized(deps.issuer, auth.why);
  const body = (await req.json().catch(() => undefined)) as Rpc | Rpc[] | undefined;
  if (body === undefined || body === null || typeof body !== "object") {
    return Response.json(error(null, -32700, "parse error"), { status: 400, headers: CORS_HEADERS });
  }
  const now = deps.now?.() ?? Date.now();
  await deps.store.touch(auth.connection.id, new Date(now));
  const batch = Array.isArray(body);
  const replies = (await Promise.all((batch ? body : [body]).map((m) => dispatch(m, auth.connection, auth.member, deps)))).filter((r): r is NonNullable<Reply> => r !== null);
  if (!replies.length) return new Response(null, { status: 202, headers: CORS_HEADERS });
  return Response.json(batch ? replies : replies[0], { headers: CORS_HEADERS });
}

async function dispatch(msg: Rpc, connection: McpConnection, member: McpMember, deps: ServerDeps): Promise<Reply> {
  if (!msg || typeof msg !== "object" || msg.jsonrpc !== "2.0" || typeof msg.method !== "string") {
    return msg && typeof msg === "object" && "method" in msg ? error(msg.id, -32600, "invalid request") : null;
  }
  const isNotice = !("id" in msg);
  const params = (msg.params && typeof msg.params === "object" ? msg.params : {}) as Record<string, unknown>;
  const reply = await answer(msg.method, params, connection, member, deps, msg.id);
  return isNotice ? null : reply;
}

async function answer(method: string, params: Record<string, unknown>, connection: McpConnection, member: McpMember, deps: ServerDeps, id: unknown): Promise<Reply> {
  switch (method) {
    case "initialize":
      return result(id, {
        protocolVersion: negotiateVersion(params.protocolVersion),
        capabilities: { tools: { listChanged: false } },
        serverInfo: SERVER_INFO,
        instructions:
          "The organization's knowledge, read as the signed-in person: ask the knowledge base (with sources), check copy against the brand, find approved assets and P.O.P prompt templates. Customer and secret data are never returned.",
      });
    case "ping":
      return result(id, {});
    case "notifications/initialized":
    case "notifications/cancelled":
      return null;
    case "tools/list": {
      const { tools } = await deps.store.settings();
      return result(id, { tools: tools.map((t) => TOOL_SPECS[t]) });
    }
    case "tools/call":
      return callTool(params, connection, member, deps, id);
    default:
      return error(id, -32601, `method not found: ${method}`);
  }
}

async function callTool(params: Record<string, unknown>, connection: McpConnection, member: McpMember, deps: ServerDeps, id: unknown): Promise<Reply> {
  const name = params.name;
  const args = (params.arguments && typeof params.arguments === "object" ? params.arguments : {}) as Record<string, unknown>;
  const settings = await deps.store.settings();
  const audit = (result: "ok" | "warn" | "bad", detail: Record<string, unknown>) =>
    deps.store.audit({
      actor: { login: member.login, name: member.name },
      category: "mcp",
      action: "mcp.tool",
      target: typeof name === "string" ? name.slice(0, 60) : "?",
      result,
      detail: { connection: connection.id, client: connection.clientName, ...detail },
    });
  if (!isMcpTool(name) || !settings.tools.includes(name)) {
    await audit("bad", { refused: "tool not open" });
    return error(id, -32602, `unknown tool: ${typeof name === "string" ? name : "?"}`);
  }
  const out = await runTool(name, args, deps.backend(connection, member), settings.maxLevel, new Date(deps.now?.() ?? Date.now()));
  await audit(out.result, { maxLevel: settings.maxLevel, ...out.detail });
  return result(id, { content: [{ type: "text", text: out.text }], structuredContent: out.structured, isError: out.isError });
}

/** GET (a server-sent stream) and DELETE (a session's end) are not offered: this server keeps no session. */
export const methodNotAllowed = () => new Response(null, { status: 405, headers: { ...CORS_HEADERS, Allow: "POST, OPTIONS" } });
