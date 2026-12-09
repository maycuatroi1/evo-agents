"use client";

import "@xyflow/react/dist/style.css";
import {
  Background,
  Controls,
  Handle,
  Position,
  ReactFlow,
  type Connection,
  type Edge,
  type Node,
  type NodeChange,
  type NodeProps,
} from "@xyflow/react";
import { useMemo } from "react";
import { Chip } from "@/components/ui/Chip";
import { usePrefs, useT } from "@/components/ui/PrefsProvider";
import type { MessageKey } from "@/lib/i18n";
import { PORT_TYPES, accepts, edgeType, outputOf, type FlowGraph, type FlowNode } from "@/lib/flow/graph";
import type { NodeResult } from "@/lib/flow/run";
import { KIND_COLOR, KIND_GLYPH, PORT_COLOR, STATUS_TONE, usd, type FlowViewData } from "./types";

type FlowNodeData = Record<string, unknown> & {
  node: FlowNode;
  result: NodeResult | null;
  stale: boolean;
  estimate: number;
  proposed: boolean;
  selected: boolean;
  thumb: string | null;
  hasIn: boolean;
  hasOut: boolean;
};

const HANDLE = "!h-3 !w-3 !border-2 !border-panel !bg-line-2";

function FlowNodeCard({ data }: NodeProps<Node<FlowNodeData>>) {
  const t = useT();
  const { node, result, proposed } = data;
  const status = result?.status;
  const cost = result && !data.stale ? result.costUsd : data.estimate;
  return (
    <div
      className={`w-[200px] rounded-[12px] border bg-panel text-xs shadow-sm transition-[box-shadow,opacity] duration-150 ${
        proposed ? "border-dashed border-signal opacity-80" : "border-line-2"
      } ${data.selected ? "ring-2 ring-focus" : ""}`}
      style={{ borderTopColor: proposed ? undefined : KIND_COLOR[node.kind], borderTopWidth: proposed ? undefined : 3 }}
    >
      {data.hasIn && <Handle type="target" position={Position.Left} className={HANDLE} isConnectable={!proposed} />}
      <div className="flex items-center gap-2 px-2.5 pt-2">
        <span aria-hidden className="grid h-6 min-w-6 place-items-center rounded-md px-1 font-mono text-[10px] font-bold text-bg" style={{ background: KIND_COLOR[node.kind] }}>
          {KIND_GLYPH[node.kind]}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate font-semibold text-ink">{node.title}</span>
          <span className="block truncate font-mono text-[10px] uppercase tracking-wide text-ink-3">{t(`flow.kind.${node.kind}` as MessageKey)}</span>
        </span>
      </div>
      {data.thumb && (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={data.thumb} alt="" className="mx-2.5 mt-2 block h-20 w-[calc(100%-20px)] rounded-md bg-stage object-cover" />
      )}
      {!data.thumb && node.config.text && <p className="m-0 mx-2.5 mt-1.5 line-clamp-2 text-ink-2">{node.config.text}</p>}
      <div className="flex flex-wrap items-center justify-between gap-1.5 px-2.5 pb-2 pt-1.5">
        {proposed ? (
          <span className="font-semibold text-signal-ink">{t("flow.node.proposed")}</span>
        ) : status ? (
          <span className="flex items-center gap-1">
            <Chip tone={STATUS_TONE[status]}>{t(`flow.status.${status}` as MessageKey)}</Chip>
            {data.stale && <span className="text-[10px] text-warn">{t("flow.node.stale")}</span>}
          </span>
        ) : (
          <span className="text-ink-3">{t("flow.node.notRun")}</span>
        )}
        <span className="font-mono text-[11px] text-ink-2" title={t(result && !data.stale ? "flow.node.costSpent" : "flow.node.costEstimate")}>
          {cost ? `${result && !data.stale ? "" : "~"}${usd(cost)} USD` : t("flow.node.free")}
        </span>
      </div>
      {data.hasOut && <Handle type="source" position={Position.Right} className={HANDLE} isConnectable={!proposed} />}
    </div>
  );
}

const NODE_TYPES = { flow: FlowNodeCard };

const thumbOf = (r: NodeResult | null, urls: FlowViewData["urls"]): string | null => {
  const m = r?.media ?? r?.stills?.[0] ?? null;
  if (m?.kind === "url") return m.url;
  if (m?.kind === "asset" && urls[m.assetId]?.contentType.startsWith("image/")) return urls[m.assetId]!.url;
  return null;
};

/** The canvas: the flow's nodes as cards with their status and cost, edges colored by the type they carry, and the
 * crew's open proposals drawn dashed until the person adds them. */
export function FlowCanvas({
  graph,
  view,
  proposalId,
  selected,
  editable,
  onSelect,
  onMove,
  onConnect,
  onRemoveEdges,
}: {
  graph: FlowGraph;
  view: FlowViewData;
  proposalId: string | null;
  selected: string | null;
  editable: boolean;
  onSelect: (id: string | null) => void;
  onMove: (id: string, x: number, y: number, done: boolean) => void;
  onConnect: (from: string, to: string) => void;
  onRemoveEdges: (ids: string[]) => void;
}) {
  const { t, theme } = usePrefs();
  const stale = useMemo(() => new Set(view.stale), [view.stale]);
  const proposal = view.proposals.find((p) => p.id === proposalId) ?? view.proposals[0] ?? null;

  const { nodes, edges } = useMemo(() => {
    const own = graph.nodes.map((n): Node<FlowNodeData> => {
      const result = view.results[n.id] ?? null;
      return {
        id: n.id,
        type: "flow",
        position: { x: n.x, y: n.y },
        draggable: editable,
        data: {
          node: n,
          result,
          stale: !result || stale.has(n.id),
          estimate: view.estimates[n.id] ?? 0,
          proposed: false,
          selected: n.id === selected,
          thumb: thumbOf(result, view.urls),
          hasIn: Object.keys(accepts(n)).length > 0,
          hasOut: outputOf(n, graph) !== null,
        },
        ariaLabel: `${t(`flow.kind.${n.kind}` as MessageKey)}: ${n.title}`,
      };
    });
    const ids = new Set(graph.nodes.map((n) => n.id));
    const extra = (proposal?.ops.add.nodes ?? [])
      .filter((n) => !ids.has(n.id))
      .map(
        (n): Node<FlowNodeData> => ({
          id: n.id,
          type: "flow",
          position: { x: n.x, y: n.y },
          draggable: false,
          selectable: false,
          data: { node: n, result: null, stale: true, estimate: proposal?.estimates[n.id] ?? 0, proposed: true, selected: false, thumb: null, hasIn: true, hasOut: n.kind !== "output" },
          ariaLabel: `${t("flow.node.proposed")}: ${n.title}`,
        }),
      );
    const typed = graph.edges.map((e): Edge => {
      const type = edgeType(graph, e);
      return {
        id: e.id,
        source: e.from,
        target: e.to,
        deletable: editable,
        style: { stroke: type ? PORT_COLOR[type] : "var(--line-2)", strokeWidth: 2 },
        ariaLabel: type ? t(`flow.port.${type}` as MessageKey) : undefined,
      };
    });
    const both = { nodes: [...graph.nodes, ...(proposal?.ops.add.nodes ?? [])], edges: [...graph.edges, ...(proposal?.ops.add.edges ?? [])] };
    const dashed = (proposal?.ops.add.edges ?? []).map((e): Edge => {
      const type = edgeType(both, e);
      return {
        id: `p:${e.id}`,
        source: e.from,
        target: e.to,
        selectable: false,
        deletable: false,
        animated: true,
        style: { stroke: type ? PORT_COLOR[type] : "var(--line-2)", strokeWidth: 1.6, strokeDasharray: "6 5", opacity: 0.8 },
      };
    });
    const removed = new Set(proposal?.ops.remove ?? []);
    return { nodes: [...own, ...extra], edges: [...typed.map((e) => (removed.has(e.id) ? { ...e, style: { ...e.style, opacity: 0.3, strokeDasharray: "2 4" } } : e)), ...dashed] };
  }, [graph, view, proposal, selected, editable, stale, t]);

  // On a phone the whole flow fitted is too small to read: open on its first nodes at a readable zoom instead.
  const narrow = typeof window !== "undefined" && window.matchMedia("(max-width: 639px)").matches;
  const least = (v: number[]) => (v.length ? Math.min(...v) : 0);
  const start = { x: 16 - least(graph.nodes.map((n) => n.x)) * 0.8, y: 16 - least(graph.nodes.map((n) => n.y)) * 0.8, zoom: 0.8 };

  function onNodesChange(changes: NodeChange<Node<FlowNodeData>>[]) {
    for (const c of changes) if (c.type === "position" && c.position) onMove(c.id, Math.round(c.position.x), Math.round(c.position.y), !c.dragging);
  }

  return (
    <div className="relative h-full min-h-[420px] w-full" role="region" aria-label={t("flow.canvas.label")}>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={NODE_TYPES}
        onNodesChange={onNodesChange}
        onNodeClick={(_, n) => onSelect(n.data.proposed ? null : n.id)}
        onPaneClick={() => onSelect(null)}
        onConnect={(c: Connection) => c.source && c.target && onConnect(c.source, c.target)}
        onEdgesDelete={(es) => onRemoveEdges(es.filter((e) => !e.id.startsWith("p:")).map((e) => e.id))}
        nodesConnectable={editable}
        deleteKeyCode={editable ? ["Backspace", "Delete"] : null}
        fitView={!narrow}
        fitViewOptions={{ padding: 0.15, maxZoom: 1, nodes: graph.nodes.length ? graph.nodes.map((n) => ({ id: n.id })) : undefined }}
        defaultViewport={narrow ? start : undefined}
        minZoom={0.25}
        proOptions={{ hideAttribution: true }}
        colorMode={theme === "light" ? "light" : "dark"}
      >
        <Background gap={24} color="var(--line)" />
        <Controls showInteractive={false} />
      </ReactFlow>
      <ul aria-label={t("flow.legend")} className="pointer-events-none absolute left-3 top-3 m-0 hidden list-none flex-wrap gap-x-3 gap-y-1 rounded-[10px] border border-line bg-panel/90 px-3 py-2 text-[11px] text-ink-2 sm:flex">
        {PORT_TYPES.map((p) => (
          <li key={p} className="flex items-center gap-1.5">
            <span aria-hidden className="h-0.5 w-4 rounded" style={{ background: PORT_COLOR[p] }} />
            {t(`flow.port.${p}` as MessageKey)}
          </li>
        ))}
      </ul>
    </div>
  );
}
