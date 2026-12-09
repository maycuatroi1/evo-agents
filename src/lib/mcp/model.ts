import { createHash, randomBytes, timingSafeEqual } from "node:crypto";

// The organization's MCP server, the parts with no database: its tools, the data levels an admin may open them to,
// the OAuth 2.1 pieces the MCP authorization spec asks of a server (PKCE S256, exact redirect URIs, hashed tokens)
// and the protocol versions it speaks. Customer and secret data never leave, whatever the settings say.

export const MCP_TOOLS = ["ask_knowledge", "check_content", "find_assets", "find_templates"] as const;
export type McpTool = (typeof MCP_TOOLS)[number];

export function isMcpTool(v: unknown): v is McpTool {
  return typeof v === "string" && (MCP_TOOLS as readonly string[]).includes(v);
}

/** The levels an admin may open the server to, lowest first: customer and secret are not among them. */
export const MCP_LEVELS = ["public", "internal"] as const;
export type McpLevel = (typeof MCP_LEVELS)[number];

export interface McpSettings {
  tools: McpTool[];
  maxLevel: McpLevel;
}

export const DEFAULT_SETTINGS: McpSettings = { tools: [...MCP_TOOLS], maxLevel: "internal" };

/** The settings as stored, read back so that nothing above internal and no unknown tool comes out of them. */
export function readSettings(row: { tools: unknown; maxLevel: unknown } | null | undefined): McpSettings {
  if (!row) return DEFAULT_SETTINGS;
  const tools = Array.isArray(row.tools) ? MCP_TOOLS.filter((t) => (row.tools as unknown[]).includes(t)) : [];
  const maxLevel = (MCP_LEVELS as readonly unknown[]).includes(row.maxLevel) ? (row.maxLevel as McpLevel) : "public";
  return { tools, maxLevel };
}

/** Whether data labelled `label` may leave under `max`. Only public and internal labels ever may: customer, secret, a
 * level the ladder of this app does not know and no label at all are held back. */
export function levelAllowed(label: string | null | undefined, max: McpLevel): boolean {
  const at = (MCP_LEVELS as readonly (string | null | undefined)[]).indexOf(label);
  return at >= 0 && at <= MCP_LEVELS.indexOf(max);
}

/** The level of what the app itself keeps (brand brain, rules, assets, P.O.P templates): internal to the organization. */
export const WORKSPACE_LEVEL: McpLevel = "internal";

export const SUPPORTED_PROTOCOL_VERSIONS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"] as const;

/** The version the server answers an initialize with: the client's when supported, else the latest. */
export function negotiateVersion(asked: unknown): string {
  return typeof asked === "string" && (SUPPORTED_PROTOCOL_VERSIONS as readonly string[]).includes(asked) ? asked : SUPPORTED_PROTOCOL_VERSIONS[0];
}

export const ACCESS_TTL_MS = 60 * 60_000;
export const REFRESH_TTL_MS = 30 * 24 * 60 * 60_000;
export const CODE_TTL_MS = 5 * 60_000;
export const LINK_TTL_SECONDS = 600;

export const newToken = (prefix: string) => `${prefix}_${randomBytes(32).toString("base64url")}`;
export const tokenHash = (token: string) => createHash("sha256").update(token).digest("hex");

/** RFC 7636 S256: the challenge is the base64url SHA-256 of the verifier. */
export function pkceMatches(verifier: string, challenge: string): boolean {
  if (!/^[A-Za-z0-9._~-]{43,128}$/.test(verifier)) return false;
  const made = Buffer.from(createHash("sha256").update(verifier).digest("base64url"));
  const want = Buffer.from(challenge);
  return made.length === want.length && timingSafeEqual(made, want);
}

/** A redirect URI a client may register: https anywhere, http only to this machine (a desktop client's loopback), or a
 * private scheme of a native app; never with a fragment. */
export function redirectUriAllowed(raw: unknown): raw is string {
  if (typeof raw !== "string" || raw.length > 500) return false;
  let u: URL;
  try {
    u = new URL(raw);
  } catch {
    return false;
  }
  if (u.hash) return false;
  if (u.protocol === "https:") return true;
  if (u.protocol === "http:") return u.hostname === "localhost" || u.hostname === "127.0.0.1" || u.hostname === "[::1]";
  return /^[a-z][a-z0-9+.-]*:$/.test(u.protocol) && !["javascript:", "data:", "file:", "vbscript:"].includes(u.protocol);
}

export interface ToolSpec {
  name: McpTool;
  title: string;
  description: string;
  inputSchema: Record<string, unknown>;
}

const spaceArg = { type: "string", description: "The brand space's slug; without it, every brand space of the person." };

export const TOOL_SPECS: Record<McpTool, ToolSpec> = {
  ask_knowledge: {
    name: "ask_knowledge",
    title: "Ask the knowledge base",
    description:
      "Search the organization's knowledge graph (brand spaces, campaigns, insights, audiences, brand rules, research) as the signed-in person, and get the passages that answer the question with their sources. Only what the organization lets assistants read comes back.",
    inputSchema: {
      type: "object",
      properties: { question: { type: "string", minLength: 1, maxLength: 500 }, space: spaceArg },
      required: ["question"],
    },
  },
  check_content: {
    name: "check_content",
    title: "Check content against the brand",
    description:
      "Check a piece of copy against a brand space's brand brain (banned vocabulary, leadership standards) and its active brand rules. Returns each finding and whether the text passes. Nothing is stored.",
    inputSchema: {
      type: "object",
      properties: { text: { type: "string", minLength: 1, maxLength: 20000 }, space: spaceArg },
      required: ["text"],
    },
  },
  find_assets: {
    name: "find_assets",
    title: "Find approved assets",
    description:
      "Find assets of the brand library cleared for use (uploaded, with usage rights set and not expired), by name or tag, optionally for one channel. Each comes with a download link that expires in minutes.",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string", maxLength: 200 },
        channel: { type: "string", enum: ["social", "web", "ooh", "print", "video", "email", "branch"] },
        space: spaceArg,
        limit: { type: "integer", minimum: 1, maximum: 20 },
      },
    },
  },
  find_templates: {
    name: "find_templates",
    title: "Find P.O.P prompt templates",
    description:
      "Search the approved P.O.P prompt templates (Purpose, Organization context, Prompt detail) of the brand spaces, the most reused first, and get each one's composed prompt.",
    inputSchema: {
      type: "object",
      properties: { query: { type: "string", maxLength: 200 }, space: spaceArg, limit: { type: "integer", minimum: 1, maximum: 20 } },
    },
  },
};
