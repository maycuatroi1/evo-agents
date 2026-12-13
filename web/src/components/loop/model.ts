import {
  Ban,
  Binoculars,
  CircleCheck,
  ClipboardCheck,
  CircleDot,
  CircleMinus,
  CirclePause,
  CirclePlay,
  Clock,
  FilePen,
  type LucideIcon,
  MessageSquare,
  Route,
  ScanSearch,
  Telescope,
  TimerOff,
  Truck,
} from "lucide-react";

import type { StatusLook } from "@/components/status/status-badge";
import {
  type BaselineItem,
  type BoardGoal,
  type BoardGroup,
  type BoardItem,
  type BoardProposal,
  type GoalMetric,
  ITEM_KINDS,
  ITEM_STATES,
  type ItemKind,
  type ItemsFilter,
  type ItemState,
  type LoopGoal,
  type LoopItem,
  type ProjectGoal,
} from "@/lib/loop-queries";

export const STATE_LOOKS: Record<ItemState, StatusLook> = {
  queued: { tone: "neutral", icon: Clock },
  running: { tone: "running", icon: CirclePlay, dot: "live" },
  watching: { tone: "neutral", icon: Binoculars },
  waiting_human: { tone: "attention", icon: MessageSquare },
  done: { tone: "success", icon: CircleCheck },
  cancelled: { tone: "outline", icon: Ban },
};

export const KIND_ICONS: Record<ItemKind, LucideIcon> = {
  brainstorm: Telescope,
  discover: ScanSearch,
  use_case: Route,
  build: FilePen,
  deliver: Truck,
  act: ClipboardCheck,
};

export type GoalWord = "active" | "paused" | "achieved" | "dropped" | "expired" | "closed";

export const GOAL_LOOKS: Record<GoalWord, StatusLook> = {
  active: { tone: "neutral", icon: CircleDot },
  paused: { tone: "outline", icon: CirclePause },
  achieved: { tone: "success", icon: CircleCheck },
  dropped: { tone: "outline", icon: CircleMinus },
  expired: { tone: "neutral", icon: TimerOff },
  closed: { tone: "outline", icon: CircleMinus },
};

export function goalWord(goal: Pick<ProjectGoal, "status" | "close_reason">): GoalWord {
  if (goal.status === "closed") return goal.close_reason ?? "closed";
  return goal.status;
}

const STATE_ORDER: readonly ItemState[] = ["running", "waiting_human", "queued", "watching", "done", "cancelled"];

export function isItemState(value: string | null): value is ItemState {
  return value !== null && (ITEM_STATES as readonly string[]).includes(value);
}

export function isItemKind(value: string | null): value is ItemKind {
  return value !== null && (ITEM_KINDS as readonly string[]).includes(value);
}

const GOAL_REF = /^(?:G-[1-9][0-9]{0,8}|[a-z0-9][a-z0-9-]{0,63})$/;

export type LoopView = "state" | "chain";

export type LoopFilters = ItemsFilter & { view: LoopView };

export const NO_LOOP_FILTERS: LoopFilters = { state: null, kind: null, goal: null, open: false, view: "state" };

type Params = { get: (name: string) => string | null };

export function readLoopFilters(params: Params): LoopFilters {
  const state = params.get("state");
  const kind = params.get("kind");
  const goal = params.get("goal");
  return {
    state: isItemState(state) ? state : null,
    kind: isItemKind(kind) ? kind : null,
    goal: goal && GOAL_REF.test(goal) ? goal : null,
    open: false,
    view: params.get("view") === "chain" ? "chain" : "state",
  };
}

export function loopSearch(filters: LoopFilters): string {
  const params = new URLSearchParams();
  if (filters.state) params.set("state", filters.state);
  if (filters.kind) params.set("kind", filters.kind);
  if (filters.goal) params.set("goal", filters.goal);
  if (filters.view === "chain") params.set("view", "chain");
  return params.toString();
}

export function itemsFilterOf(filters: LoopFilters): ItemsFilter {
  return { state: filters.state, kind: filters.kind, goal: filters.goal, open: filters.open };
}

export function byState(items: readonly LoopItem[]): LoopItem[] {
  return [...items].sort(
    (a, b) => STATE_ORDER.indexOf(a.state) - STATE_ORDER.indexOf(b.state) || Date.parse(b.updated_at) - Date.parse(a.updated_at) || b.id - a.id,
  );
}

export type ChainRow = { item: LoopItem; depth: number };
export type Chain = { root: number; rows: ChainRow[]; updated: number };

export function chainsOf(items: readonly LoopItem[]): Chain[] {
  const byRoot = new Map<number, LoopItem[]>();
  for (const item of items) byRoot.set(item.root, [...(byRoot.get(item.root) ?? []), item]);
  const chains: Chain[] = [];
  for (const [root, members] of byRoot) {
    const ids = new Set(members.map((item) => item.id));
    const children = new Map<number | null, LoopItem[]>();
    for (const item of [...members].sort((a, b) => a.id - b.id)) {
      const parent = item.parent !== null && ids.has(item.parent) ? item.parent : null;
      children.set(parent, [...(children.get(parent) ?? []), item]);
    }
    const rows: ChainRow[] = [];
    const walk = (parent: number | null, depth: number) => {
      for (const item of children.get(parent) ?? []) {
        rows.push({ item, depth });
        walk(item.id, depth + 1);
      }
    };
    walk(null, 0);
    chains.push({ root, rows, updated: Math.max(...members.map((item) => Date.parse(item.updated_at))) });
  }
  return chains.sort((a, b) => b.updated - a.updated || b.root - a.root);
}

export function subjectOf(item: Pick<LoopItem, "kind" | "goal" | "claim" | "use_case" | "plan">): string | null {
  switch (item.kind) {
    case "brainstorm":
      return item.goal;
    case "discover":
    case "act":
      return item.claim?.code ?? item.goal;
    case "use_case":
      return item.claim?.code ?? item.use_case?.document ?? null;
    case "build":
      return item.use_case?.code ?? item.claim?.code ?? null;
    case "deliver":
      return item.plan ?? item.use_case?.code ?? null;
  }
}

export function metricParts(metric: GoalMetric): { key: string; aggregate: string; days: number; comparator: string; target: number; tenant: string | null } {
  return {
    key: metric.key,
    aggregate: metric.aggregate,
    days: metric.window_days ?? 90,
    comparator: metric.comparator,
    target: metric.target,
    tenant: metric.tenant ?? null,
  };
}

export function progressOf(metric: GoalMetric | null, figure: LoopGoal | null): number | null {
  if (!metric || !figure || figure.value === null) return null;
  const { value } = figure;
  const { target } = metric;
  if (figure.reached) return 100;
  if (metric.comparator === ">=" || metric.comparator === ">") {
    return target > 0 && value >= 0 ? Math.min(100, (value / target) * 100) : null;
  }
  return value > 0 && target >= 0 ? Math.min(100, (target / value) * 100) : null;
}

export type ItemCounts = Readonly<Record<string, number>>;

export function countOf(items: ItemCounts | null | undefined, state: ItemState): number {
  return items?.[state] ?? 0;
}

export function openCount(items: ItemCounts): number {
  return countOf(items, "queued") + countOf(items, "running") + countOf(items, "watching") + countOf(items, "waiting_human");
}

export function totalCount(items: ItemCounts): number {
  return ITEM_STATES.reduce((sum, state) => sum + countOf(items, state), 0);
}

export function boardGroups(items: readonly BoardItem[]): Map<BoardGroup, BoardItem[]> {
  const groups = new Map<BoardGroup, BoardItem[]>();
  for (const item of items) groups.set(item.group, [...(groups.get(item.group) ?? []), item]);
  return groups;
}

export type ProposalItem = BoardItem & { proposal: BoardProposal };

export type ProposalRun = {
  run: number | null;
  since: string | null;
  reason: string | null;
  items: ProposalItem[];
};

export type ProposalGroup = { key: string; goal: BoardGoal | null; runs: ProposalRun[]; count: number };

export function isProposal(item: BoardItem): item is ProposalItem {
  return item.kind === "claim_proposal" && item.proposal != null;
}

function goalNumber(goal: BoardGoal | null): number {
  return goal ? Number(goal.code.replace(/^G-/, "")) : Number.POSITIVE_INFINITY;
}

function proposalRuns(found: Map<number | null, ProposalItem[]>): ProposalRun[] {
  return [...found]
    .map(([run, listed]) => {
      const items = [...listed].sort((a, b) => a.proposal.id - b.proposal.id);
      const shared = items.length > 1 && new Set(items.map((item) => item.proposal.reason)).size === 1;
      return { run, since: items[0]?.since ?? null, reason: shared ? (items[0]?.proposal.reason ?? null) : null, items };
    })
    .sort((a, b) => (b.run ?? -1) - (a.run ?? -1));
}

export function proposalGroups(items: readonly BoardItem[]): ProposalGroup[] {
  const groups = new Map<string, { goal: BoardGoal | null; runs: Map<number | null, ProposalItem[]> }>();
  for (const item of items.filter(isProposal)) {
    const key = item.proposal.goal?.code ?? "none";
    const group = groups.get(key) ?? { goal: item.proposal.goal ?? null, runs: new Map() };
    group.runs.set(item.proposal.run, [...(group.runs.get(item.proposal.run) ?? []), item]);
    groups.set(key, group);
  }
  return [...groups]
    .map(([key, group]) => {
      const runs = proposalRuns(group.runs);
      return { key, goal: group.goal, runs, count: runs.reduce((sum, run) => sum + run.items.length, 0) };
    })
    .sort((a, b) => goalNumber(a.goal) - goalNumber(b.goal));
}

export function idsByCanvas(items: readonly ProposalItem[]): Map<string, number[]> {
  const found = new Map<string, number[]>();
  for (const item of items) found.set(item.proposal.canvas, [...(found.get(item.proposal.canvas) ?? []), item.proposal.id]);
  return found;
}

export const BASELINE_STATES = ["undelivered", "delivering", "unknown", "delivered"] as const satisfies readonly BaselineItem["state"][];

export type BacklogGroup = { heading: string | null; items: BaselineItem[]; counts: Record<BaselineItem["state"], number> };

export function backlogGroups(items: readonly BaselineItem[]): BacklogGroup[] {
  const found = new Map<string | null, BacklogGroup>();
  for (const item of items) {
    const heading = item.heading || null;
    let group = found.get(heading);
    if (!group) {
      group = { heading, items: [], counts: { undelivered: 0, delivering: 0, unknown: 0, delivered: 0 } };
      found.set(heading, group);
    }
    group.items.push(item);
    group.counts[item.state] += 1;
  }
  const groups = [...found.values()];
  return [...groups.filter((group) => group.heading !== null), ...groups.filter((group) => group.heading === null)];
}

export function backlogOpen(items: readonly BaselineItem[]): number {
  return items.filter((item) => item.state === "undelivered").length;
}
