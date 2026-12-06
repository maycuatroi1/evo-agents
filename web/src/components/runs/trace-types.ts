import { type RunMove } from "./log-model";
import type { RunEvent } from "./queries";
import { type DiffStat } from "./trace-diff";

export const OUTPUT_LINES = 20;
export const TRACE_VIRTUAL_THRESHOLD = 500;
export const TOOL_KINDS = ["read", "edit", "delete", "move", "search", "execute", "think", "fetch", "switch_mode", "other"] as const;
export type ToolKind = (typeof TOOL_KINDS)[number];
export type ToolStatus = "pending" | "in_progress" | "completed" | "failed";
export type Tone = "ok" | "error" | null;

export type ToolCall = {
  id: string | null;
  title: string | null;
  kind: ToolKind;
  arg: string | null;
  status: ToolStatus;
  startedAt: string;
  endedAt: string | null;
  ms: number | null;
  exitCode: number | null;
  description: string | null;
  output: string | null;
  diff: DiffStat | null;
  change: string | null;
  input: string | null;
};

export type Thought = { text: string; ms: number };
export type PlanEntry = { content: string; status: "pending" | "in_progress" | "completed"; priority: string | null };
export type RawEvent = { seq: number; at: string; label: string; json: string };

export type Base = { key: string; seq: number; at: string };
export type AgentItem = Base & { type: "agent"; text: string; thought: Thought | null; endAt: string };
export type ToolItem = Base & { type: "tool"; tool: ToolCall };
export type TraceItem =
  | AgentItem
  | ToolItem
  | (Base & { type: "plan"; entries: PlanEntry[] })
  | (Base & { type: "user"; text: string; from: string | null; decisionId: number | null; files: unknown })
  | (Base & { type: "move"; move: RunMove })
  | (Base & { type: "system"; text: string; tone: Tone; output: string | null })
  | (Base & { type: "ask"; decisionId: number; question: string; category: string | null; step: string | null })
  | (Base & { type: "raw"; events: RawEvent[] });

export type TraceEvent = Pick<RunEvent, "seq" | "at" | "kind" | "body">;
