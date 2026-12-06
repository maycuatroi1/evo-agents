import { AGENT_TOOLS } from "./run-tasks";
import { commandGist } from "./shell-command";
import type { ToolCall, ToolItem, TraceItem } from "./trace-model";

export const INTENTS = ["explore", "edit", "test", "check", "git", "github", "hub-read", "hub", "run", "tool"] as const;
export type Intent = (typeof INTENTS)[number];

export type ToolGroup = {
  type: "group";
  key: string;
  seq: number;
  at: string;
  intent: Intent;
  calls: ToolItem[];
};

export type Delegation = {
  type: "delegation";
  key: string;
  seq: number;
  at: string;
  calls: ToolItem[];
};

export type NormalItem = Exclude<TraceItem, { type: "tool" } | { type: "raw" }> | ToolGroup | Delegation;

export function isAgentCall(tool: Pick<ToolCall, "title">): boolean {
  return tool.title !== null && AGENT_TOOLS.has(tool.title);
}

const PREFIX = /^(?:(?:timeout\s+\S+|env|time|nice|uv\s+run|poetry\s+run|[A-Za-z_][A-Za-z0-9_]*=(?:"[^"]*"|'[^']*'|\S*))\s+)+/;

const EXPLORE = /^(?:cat|sed|head|tail|less|more|rg|grep|egrep|ls|find|fd|tree|wc|pwd|stat|file|du|jq|diff|nl|awk|git\s+(?:status|diff|log|show|branch|rev-parse|ls-files|blame|grep))\b/;
const TEST = /^(?:pytest|vitest|jest|playwright|python3?\s+-m\s+pytest|go\s+test|cargo\s+test|(?:pnpm|npm|yarn|bun)\s+(?:run\s+|exec\s+)?(?:test|e2e|vitest|playwright)\b)/;
const CHECK = /^(?:ruff|mypy|pyright|eslint|tsc|lint-imports|prettier|biome|black|isort|(?:pnpm|npm|yarn|bun)\s+(?:run\s+|exec\s+)?(?:lint|typecheck|check|format|eslint|tsc)\b)/;

export function programOf(command: string): string {
  return commandGist(command).replace(PREFIX, "").trim();
}

const HUB_PROGRAM = /^(?:evo-agents|evo-ak|evo)\b/;
const HUB_READ_WORDS = new Set(["show", "list", "get", "handoff", "read", "search", "status", "events", "inbox", "tail", "logs", "info", "whoami"]);

export function hubAccess(command: string): "read" | "write" {
  const words = programOf(command).split(/\s+/).slice(1);
  if (words[0] === "worker" && words[1] === "plan") return "read";
  const head = words.filter((word) => !word.startsWith("-")).slice(0, 4);
  return head.some((word) => HUB_READ_WORDS.has(word)) ? "read" : "write";
}

export function intentOf(tool: Pick<ToolCall, "kind" | "arg" | "title">): Intent {
  switch (tool.kind) {
    case "read":
    case "search":
    case "fetch":
      return "explore";
    case "edit":
    case "delete":
    case "move":
      return "edit";
    case "execute": {
      const program = programOf(tool.arg ?? tool.title ?? "");
      if (EXPLORE.test(program)) return "explore";
      if (TEST.test(program)) return "test";
      if (CHECK.test(program)) return "check";
      if (/^git\b/.test(program)) return "git";
      if (/^gh\b/.test(program)) return "github";
      if (HUB_PROGRAM.test(program)) return hubAccess(program) === "read" ? "hub-read" : "hub";
      return "run";
    }
    default:
      return "tool";
  }
}

export function callFailed(tool: ToolCall): boolean {
  if (tool.exitCode === 1 && tool.kind === "execute" && /^(?:rg|grep|egrep)\b/.test(programOf(tool.arg ?? ""))) return false;
  return tool.status === "failed" || (tool.exitCode !== null && tool.exitCode !== 0);
}

export function callRunning(tool: ToolCall): boolean {
  return tool.status === "pending" || tool.status === "in_progress";
}

export function groupByIntent(items: readonly TraceItem[]): NormalItem[] {
  const shown: NormalItem[] = [];
  let group: ToolGroup | null = null;
  let delegation: Delegation | null = null;
  for (const item of items) {
    if (item.type === "raw") continue;
    if (item.type === "tool" && isAgentCall(item.tool)) {
      group = null;
      if (delegation) delegation.calls.push(item);
      else {
        delegation = { type: "delegation", key: `d${item.key}`, seq: item.seq, at: item.at, calls: [item] };
        shown.push(delegation);
      }
      continue;
    }
    delegation = null;
    if (item.type === "tool") {
      const intent = intentOf(item.tool);
      if (group && group.intent === intent) {
        group.calls.push(item);
        continue;
      }
      group = { type: "group", key: `g${item.key}`, seq: item.seq, at: item.at, intent, calls: [item] };
      shown.push(group);
      continue;
    }
    group = null;
    shown.push(item);
  }
  return shown;
}

function baseName(path: string): string {
  const trimmed = path.replace(/["']/g, "").replace(/\/+$/, "");
  return trimmed.slice(trimmed.lastIndexOf("/") + 1) || trimmed;
}

const PATHISH = /^[\w.~/-]*[\w-]\.[A-Za-z0-9]{1,8}$|^[\w.~-]*\/[\w./-]+$/;

export function objectOf(tool: ToolCall): string | null {
  const arg = tool.arg;
  if (!arg) return null;
  if (tool.kind === "read" || tool.kind === "edit" || tool.kind === "delete" || tool.kind === "move") return baseName(arg.split(",")[0].trim());
  if (tool.kind !== "execute") return null;
  const tokens = programOf(arg).split(/\s+/);
  for (let index = tokens.length - 1; index > 0; index--) {
    const token = tokens[index].replace(/[;|&)]+$/, "");
    if (PATHISH.test(token) && !token.startsWith("-")) return baseName(token);
  }
  return null;
}

export function groupObjects(group: Pick<ToolGroup, "calls">): string[] {
  const seen = new Set<string>();
  for (const { tool } of group.calls) {
    const object = objectOf(tool);
    if (object) seen.add(object);
  }
  return [...seen];
}

export function groupPrograms(group: Pick<ToolGroup, "calls">, words = 1): string[] {
  const seen = new Set<string>();
  for (const { tool } of group.calls) {
    const program = programOf(tool.arg ?? "").split(/\s+/).slice(0, words).join(" ");
    if (program) seen.add(program);
  }
  return [...seen];
}

export function groupSpan(group: Pick<ToolGroup, "calls">): number | null {
  const first = group.calls[0].tool;
  const last = group.calls[group.calls.length - 1].tool;
  if (last.endedAt === null) return null;
  return Math.max(0, Date.parse(last.endedAt) - Date.parse(first.startedAt));
}

export function groupDiff(group: Pick<ToolGroup, "calls">): { added: number; removed: number } | null {
  let added = 0;
  let removed = 0;
  let any = false;
  for (const { tool } of group.calls) {
    if (!tool.diff) continue;
    any = true;
    added += tool.diff.added;
    removed += tool.diff.removed;
  }
  return any ? { added, removed } : null;
}

export function countCalls(items: readonly NormalItem[]): number {
  return items.reduce((sum, item) => sum + (item.type === "group" || item.type === "delegation" ? item.calls.length : 0), 0);
}
