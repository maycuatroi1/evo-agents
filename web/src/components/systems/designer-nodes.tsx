"use client";

import { Handle, type Node, type NodeProps, Position } from "@xyflow/react";
import { AppWindow, ArrowUpCircle, Bot, CalendarClock, CircleAlert, createLucideIcon, type LucideIcon, MessageCircle, MoonStar, Network, Rss, TriangleAlert } from "lucide-react";
import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { AgentAvatar } from "@/components/data/agent-avatar";
import type { Agent } from "@/lib/agents";
import type { EdgeKind, NodeKind, Service, SpecNode, SystemProblem } from "@/lib/systems";
import type { NodeState } from "@/lib/systems-observe";
import type { Ghost } from "@/lib/system-diff";
import { NODE_SIZE, ROUND_KINDS } from "@/lib/systems-layout";
import { cn } from "@/lib/utils";

export const KnowledgeGraph = createLucideIcon("knowledge-graph", [
  ["circle", { cx: "12", cy: "12", r: "2.5", key: "hub" }],
  ["circle", { cx: "4.5", cy: "6", r: "2", key: "left" }],
  ["circle", { cx: "19.5", cy: "6", r: "2", key: "right" }],
  ["circle", { cx: "12", cy: "20.5", r: "2", key: "low" }],
  ["path", { d: "M10.05 10.44 6.06 7.25", key: "hub-left" }],
  ["path", { d: "M13.95 10.44 17.94 7.25", key: "hub-right" }],
  ["path", { d: "M12 14.5v4", key: "hub-low" }],
  ["path", { d: "M6.5 6h11", key: "left-right" }],
]);

export const KIND_ICONS: Record<NodeKind, LucideIcon> = { entry: MessageCircle, agent: Bot, kg: KnowledgeGraph, curator: MoonStar, orchestrator: Network, service: AppWindow };
const SERVICE_ICONS: Record<Service, LucideIcon> = { app: AppWindow, feed: Rss, schedule: CalendarClock };

export type NodeFace = Pick<Agent, "name" | "handle" | "color" | "icon_url">;

export type SystemNodeData = {
  node: SpecNode;
  title: string;
  level: "error" | "warning" | null;
  problems: readonly SystemProblem[];
  newer: number | null;
  missing: boolean;
  selected: boolean;
  drop: EdgeKind | "none" | null;
  canChange: boolean;
  onUpgrade: (id: string, version: number) => void;
  face?: NodeFace | null;
  optimized?: boolean;
  dimmed?: boolean;
  observed?: { state: NodeState; numbers: string; ghost: boolean };
  ghost?: Ghost;
};
export type SystemFlowNode = Node<SystemNodeData, "system">;

const HANDLE =
  "!size-2.5 !rounded-full !border-2 !border-card !bg-neutral-solid hover:!bg-brand opacity-0 transition-opacity duration-fast group-hover/node:opacity-100 group-data-[selected=true]/node:opacity-100";
const STILL_HANDLE = "!size-px !min-h-0 !min-w-0 !border-0 !bg-transparent opacity-0";

export function handlesOf(kind: NodeKind) {
  const { width, height } = NODE_SIZE[kind];
  return [
    { type: "target" as const, position: Position.Left, x: 0, y: height / 2, width: 1, height: 1 },
    { type: "source" as const, position: Position.Right, x: width, y: height / 2, width: 1, height: 1 },
  ];
}

const STATE_TONE: Record<NodeState, string> = {
  idle: "bg-neutral-solid",
  working: "bg-running motion-safe:animate-pulse",
  waiting: "bg-attention",
  failed: "bg-danger",
};

function NodeStateBadge({ state, className }: { state: NodeState; className?: string }) {
  const t = useTranslations("systems.observe");
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center gap-1 text-[11px] font-medium",
        state === "failed" ? "text-danger" : state === "waiting" ? "text-attention" : state === "working" ? "text-running" : "text-muted-foreground",
        className,
      )}
      data-testid="system-node-state"
      data-state={state}
    >
      <span className={cn("size-2 rounded-full", STATE_TONE[state])} aria-hidden="true" />
      {t(`states.${state}`)}
    </span>
  );
}

function ProblemMark({ level }: { level: "error" | "warning" }) {
  const t = useTranslations("systems.designer");
  return level === "error" ? (
    <CircleAlert className="size-4 shrink-0 text-danger" aria-label={t("hasErrors")} />
  ) : (
    <TriangleAlert className="size-4 shrink-0 text-attention" aria-label={t("hasWarnings")} />
  );
}

const BADGE = "absolute grid size-5 place-items-center rounded-full border border-border-strong bg-card";

function OptimizedMark({ className }: { className: string }) {
  const t = useTranslations("systems.designer");
  return (
    <span className={cn(BADGE, "text-muted-foreground", className)} role="img" aria-label={t("optimizedBadge")} title={t("optimizedBadge")} data-testid="system-node-optimized">
      <MoonStar className="size-3" aria-hidden="true" />
    </span>
  );
}

function shapeLook(data: SystemNodeData): string {
  const { observed, level, selected, drop, ghost = null } = data;
  const tone = observed
    ? observed.ghost
      ? "border-dashed border-attention"
      : { failed: "border-danger", working: "border-running", waiting: "border-attention", idle: "border-border-strong" }[observed.state]
    : level === "error"
      ? "border-danger"
      : level === "warning"
        ? "border-attention"
        : "border-border-strong";
  return cn(
    "transition-[border-color,background-color,box-shadow] duration-fast ease-standard",
    tone,
    selected && "ring-2 ring-brand ring-offset-2 ring-offset-background",
    drop !== null && drop !== "none" && "border-brand bg-brand-soft",
    ghost !== null && "border-dashed",
    (ghost === "added" || ghost === "changed") && "border-brand",
  );
}

function Detail({ data, className }: { data: SystemNodeData; className?: string }) {
  const t = useTranslations("systems.designer");
  const { node, newer, missing, canChange } = data;
  const detail =
    node.kind === "kg"
      ? t("graphOf", { graph: node.graph ?? "default" })
      : node.profile
        ? node.version
          ? t("pinned", { handle: node.profile, version: node.version })
          : `@${node.profile}`
        : node.kind === "service"
          ? (node.detail ?? t(`services.${node.service ?? "app"}`))
          : t(`kindHint.${node.kind}`);
  return (
    <span className={cn("flex min-w-0 max-w-full items-center gap-1.5", className)}>
      <span className={cn("truncate font-mono text-[11px]", missing ? "text-danger" : "text-muted-foreground")}>{missing ? t("missing") : detail}</span>
      {newer !== null && canChange ? (
        <button
          type="button"
          className="nodrag nopan inline-flex shrink-0 cursor-pointer items-center gap-0.5 rounded-sm px-1 text-[11px] font-medium text-brand hover:bg-brand-soft focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
          onClick={(event) => {
            event.stopPropagation();
            data.onUpgrade(node.id, newer);
          }}
          aria-label={t("upgradeTo", { version: newer })}
          data-testid="system-node-upgrade"
        >
          <ArrowUpCircle className="size-3" aria-hidden="true" />
          {t("upgradeShort", { version: newer })}
        </button>
      ) : newer !== null ? (
        <span className="shrink-0 text-[11px] text-attention">{t("newerShort", { version: newer })}</span>
      ) : null}
    </span>
  );
}

function Words({ data, centred, withState }: { data: SystemNodeData; centred: boolean; withState: boolean }) {
  const t = useTranslations("systems.designer");
  const { node, title, observed, ghost = null } = data;
  return (
    <>
      <span className={cn("max-w-full truncate text-[13px] leading-snug font-medium text-foreground", ghost === "removed" && "line-through")} title={title}>
        {title}
      </span>
      {observed ? (
        <>
          {withState ? <NodeStateBadge state={observed.state} /> : null}
          <span className="max-w-full truncate text-[11px] text-muted-foreground tabular-nums" data-testid="system-node-numbers">
            {observed.ghost ? t("notInDesign") : node.kind === "service" ? (node.detail ?? t(`services.${node.service ?? "app"}`)) : observed.numbers}
          </span>
        </>
      ) : (
        <Detail data={data} className={centred ? "justify-center" : undefined} />
      )}
    </>
  );
}

function RoundShape({ data }: { data: SystemNodeData }) {
  const { node, face, observed, level } = data;
  const Icon = KIND_ICONS[node.kind];
  const above = node.kind === "orchestrator";
  return (
    <>
      <div className={cn("relative size-full rounded-full border-2 bg-card p-[3px]", shapeLook(data))}>
        {face ? (
          <AgentAvatar agent={face} size="xl" className="size-full" />
        ) : (
          <span className="grid size-full place-items-center rounded-full bg-muted text-muted-foreground">
            <Icon className="size-5" aria-hidden="true" />
          </span>
        )}
        {observed?.state === "working" && !observed.ghost ? (
          <span className="pointer-events-none absolute -inset-1.5 rounded-full border-2 border-dashed border-running motion-safe:animate-[spin_8s_linear_infinite]" aria-hidden="true" />
        ) : null}
      </div>
      {node.kind === "orchestrator" ? (
        <span className={cn(BADGE, "-right-1 -bottom-1 text-chart-4")} aria-hidden="true">
          <Network className="size-3" />
        </span>
      ) : null}
      {data.optimized ? <OptimizedMark className="-top-1 -left-1" /> : null}
      {level && !observed ? (
        <span className={cn(BADGE, "-top-1 -right-1")}>
          <ProblemMark level={level} />
        </span>
      ) : null}
      <div
        className={cn(
          "absolute left-1/2 flex w-max max-w-[200px] -translate-x-1/2 flex-col items-center gap-0.5 rounded-sm bg-background/90 px-1.5 py-0.5 text-center",
          above ? "bottom-full mb-2.5" : "top-full mt-2.5",
        )}
      >
        <Words data={data} centred withState />
      </div>
    </>
  );
}

function GraphShape({ data }: { data: SystemNodeData }) {
  const { observed, level } = data;
  return (
    <>
      <div className={cn("flex size-full items-center gap-2.5 rounded-lg border bg-card px-2.5", shapeLook(data))}>
        <span className="grid size-8 shrink-0 place-items-center rounded-md bg-chart-3/12 text-chart-3" aria-hidden="true">
          <KnowledgeGraph className="size-[18px]" />
        </span>
        <span className="flex min-w-0 flex-1 flex-col">
          <Words data={data} centred={false} withState={false} />
        </span>
        {observed ? <NodeStateBadge state={observed.state} className="self-start pt-1.5" /> : level ? <ProblemMark level={level} /> : null}
      </div>
      {data.optimized ? <OptimizedMark className="-top-2 -left-2" /> : null}
    </>
  );
}

function ServiceShape({ data }: { data: SystemNodeData }) {
  const { node, observed, level } = data;
  const Icon = SERVICE_ICONS[node.service ?? "app"];
  return (
    <div className={cn("flex size-full items-center gap-2.5 rounded-md border bg-card px-2.5", shapeLook(data))}>
      <span className="grid size-8 shrink-0 place-items-center rounded-md bg-chart-2/12 text-chart-2" aria-hidden="true">
        <Icon className="size-[18px]" />
      </span>
      <span className="flex min-w-0 flex-1 flex-col">
        <Words data={data} centred={false} withState={false} />
      </span>
      {level && !observed ? <ProblemMark level={level} /> : null}
    </div>
  );
}

function EntryShape({ data }: { data: SystemNodeData }) {
  const { observed, level } = data;
  return (
    <div className={cn("flex size-full items-center gap-2 rounded-full border bg-card pr-3 pl-3.5", shapeLook(data))}>
      <MessageCircle className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      <span className="flex min-w-0 flex-1 flex-col">
        <Words data={data} centred={false} withState={false} />
      </span>
      {observed ? <NodeStateBadge state={observed.state} /> : level ? <ProblemMark level={level} /> : null}
    </div>
  );
}

function CuratorShape({ data }: { data: SystemNodeData }) {
  const { observed, level } = data;
  return (
    <>
      <div className={cn("grid size-full place-items-center rounded-xl border border-dashed bg-card", shapeLook(data))}>
        <MoonStar className="size-5 text-muted-foreground" aria-hidden="true" />
      </div>
      {level && !observed ? (
        <span className={cn(BADGE, "-top-1.5 -right-1.5")}>
          <ProblemMark level={level} />
        </span>
      ) : null}
      <div className="absolute top-1/2 left-full ml-2.5 flex w-max max-w-[180px] -translate-y-1/2 flex-col items-start gap-0.5 rounded-sm bg-background/90 px-1.5 py-0.5">
        <Words data={data} centred={false} withState />
      </div>
    </>
  );
}

const SHAPES: Record<NodeKind, (props: { data: SystemNodeData }) => ReactNode> = {
  agent: RoundShape,
  orchestrator: RoundShape,
  kg: GraphShape,
  entry: EntryShape,
  curator: CuratorShape,
  service: ServiceShape,
};

export function SystemNode({ data }: NodeProps<SystemFlowNode>) {
  const t = useTranslations("systems.designer");
  const { node, level, selected, drop, canChange, dimmed, ghost = null } = data;
  const Shape = SHAPES[node.kind];
  return (
    <div
      className={cn(
        "group/node relative size-full transition-opacity duration-fast ease-standard",
        ghost === "added" && "opacity-60",
        ghost === "removed" && "opacity-35",
        drop === "none" && "opacity-40",
        dimmed && "opacity-30",
      )}
      data-testid="system-node"
      data-node={node.id}
      data-kind={node.kind}
      data-level={level ?? ""}
      data-selected={selected ? "true" : "false"}
      data-dimmed={dimmed ? "true" : "false"}
      data-drop={drop ?? ""}
      data-ghost={ghost ?? ""}
      data-avatar={ROUND_KINDS.has(node.kind) ? (data.face ? "profile" : "none") : undefined}
    >
      <Handle type="target" position={Position.Left} className={canChange ? HANDLE : STILL_HANDLE} isConnectable={canChange} />
      <Shape data={data} />
      {drop !== null && drop !== "none" ? (
        <span
          className="absolute -top-6 left-1/2 z-10 -translate-x-1/2 rounded-sm bg-brand px-1.5 text-[11px] font-medium whitespace-nowrap text-on-brand"
          data-testid="system-node-drop"
        >
          {t(`edgeKinds.${drop}`)}
        </span>
      ) : null}
      <Handle type="source" position={Position.Right} className={canChange ? HANDLE : STILL_HANDLE} isConnectable={canChange} />
    </div>
  );
}
