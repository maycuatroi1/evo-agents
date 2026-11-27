import type { ChipTone } from "@/components/ui/Chip";
import type { NodeKind, PortType } from "@/lib/flow/graph";
import type { NodeStatus } from "@/lib/flow/run";
import type { FlowView } from "@/lib/flow/server";

// What GET /api/campaigns/[id]/flow answers, as the browser reads it, and the colors the canvas gives kinds,
// edge types and statuses. A color always comes with a word: the kind's name, the type in the legend, the status.

export type FlowViewData = FlowView & { canEdit: boolean };
export type FlowProposalView = FlowViewData["proposals"][number];
export type FlowRunView = FlowViewData["runs"][number];
export type FlowRuleView = FlowViewData["rules"][number];

export const PORT_COLOR: Record<PortType, string> = {
  text: "var(--a-copy)",
  image: "var(--a-visual)",
  video: "var(--a-prod)",
  audio: "var(--a-comp)",
  rule: "var(--a-brand)",
  lock: "var(--bad)",
};

export const KIND_COLOR: Record<NodeKind, string> = {
  text: "var(--a-copy)",
  image: "var(--a-visual)",
  video: "var(--a-prod)",
  voice: "var(--a-comp)",
  music: "var(--a-comp)",
  lock: "var(--bad)",
  rule: "var(--a-brand)",
  check: "var(--a-brand)",
  compose: "var(--a-visual)",
  output: "var(--a-lead)",
};

/** A short glyph per kind, drawn next to its name. */
export const KIND_GLYPH: Record<NodeKind, string> = {
  text: "T",
  image: "I",
  video: "V",
  voice: "VO",
  music: "M",
  lock: "L",
  rule: "R",
  check: "C",
  compose: "+",
  output: "O",
};

export const STATUS_TONE: Record<NodeStatus, ChipTone> = {
  done: "ok",
  pass: "ok",
  sandbox: "neutral",
  pending: "signal",
  waiting: "signal",
  warn: "warn",
  blocked: "bad",
  refused: "bad",
  failed: "bad",
  stopped: "neutral",
};

export const usd = (n: number) => (n === 0 ? "0" : n < 0.01 ? n.toFixed(4) : n.toFixed(2));
