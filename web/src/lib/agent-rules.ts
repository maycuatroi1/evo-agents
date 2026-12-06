import { type Axis, LABEL_PREFIX, POOL_PREFIX } from "@/lib/agents";

export const TOOLS = ["read", "edit", "bash", "web", "agent"] as const;
export const AGENT_RUNTIMES = ["claude-code", "opencode", "codex"] as const;
export const GITHUB_APP = "github-app";
export const HOST_ENVIRONMENT = "host";
export const MCP_PREFIX = "mcp:";

export const HANDLE = /^[a-z0-9][a-z0-9-]{0,99}$/;
export const MAX_HANDLE_CHARS = 100;
export const MAX_NAME_CHARS = 80;
export const MAX_DESCRIPTION_CHARS = 1000;
export const MAX_INSTRUCTIONS_CHARS = 8000;
export const MAX_STARTERS = 4;
export const MAX_STARTER_CHARS = 120;
export const MAX_ALLOW = 200;
export const MAX_MODEL_CHARS = 200;
export const MAX_PACKS = 16;
export { COLOR } from "@/lib/avatars";
export const PALETTE = ["#2563eb", "#7c3aed", "#db2777", "#dc2626", "#d97706", "#16a34a", "#0891b2", "#4f46e5"] as const;

const SECRET = /^[a-z0-9][a-z0-9._-]{0,63}$/;
const SKILL = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;
const WORKER = /^[a-z0-9][a-z0-9._-]{0,99}$/;
const LABEL = /^[a-z0-9][a-z0-9._-]{0,39}$/;
const POOL = /^[a-z0-9][a-z0-9._-]{0,39}$/;
const MCP_SERVER = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
const LINE = /^[^\u0000-\u001f\u007f]+$/;
const PLUGIN_ENVIRONMENT = /^[a-z][a-z0-9-]{0,62}\/[a-z][a-z0-9_-]{0,62}$/;

export function normalizedItem(axis: Axis, item: string): string {
  const trimmed = item.trim();
  return axis === "worker" ? trimmed.toLowerCase() : trimmed;
}

export function validItem(axis: Axis, item: string): boolean {
  switch (axis) {
    case "credential":
      return SECRET.test(item);
    case "tool":
      return (TOOLS as readonly string[]).includes(item) || (item.startsWith(MCP_PREFIX) && MCP_SERVER.test(item.slice(MCP_PREFIX.length)));
    case "skill":
      return SKILL.test(item);
    case "worker":
      if (item.startsWith(LABEL_PREFIX)) return LABEL.test(item.slice(LABEL_PREFIX.length));
      return item.startsWith(POOL_PREFIX) ? POOL.test(item.slice(POOL_PREFIX.length)) : WORKER.test(item);
    case "project":
      return HANDLE.test(item);
    case "model":
      return LINE.test(item) && [...item].length <= MAX_MODEL_CHARS;
    case "runtime":
      return (AGENT_RUNTIMES as readonly string[]).includes(item);
    case "environment":
      return item === HOST_ENVIRONMENT || PLUGIN_ENVIRONMENT.test(item);
  }
}
