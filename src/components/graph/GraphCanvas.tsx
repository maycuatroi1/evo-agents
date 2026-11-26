"use client";

import "@xyflow/react/dist/style.css";
import { Background, Controls, Handle, Position, ReactFlow, type Edge, type Node, type NodeProps } from "@xyflow/react";
import { useMemo } from "react";
import type { GraphView, ViewNode } from "@/lib/kg/explore";
import type { Kind } from "@/lib/kg/kinds";
import { filterView, layout } from "@/lib/kg/layout";
import { usePrefs, useT } from "../ui/PrefsProvider";
import { KindMark, kindKeys } from "./kinds";

type KgNodeData = Record<string, unknown> & ViewNode & { cited: boolean; selected: boolean; dim: boolean; label: string; kindLabel: string; spaceName: string | null };

function KgNodeCard({ data }: NodeProps<Node<KgNodeData>>) {
  return (
    <div
      className={`node flex max-w-[220px] items-center gap-2 rounded-[10px] border px-2.5 py-1.5 text-xs transition-[border-color,box-shadow,opacity] duration-150 ${
        data.locked ? "border-dashed border-line-2 bg-bad-soft" : "border-line-2 bg-panel"
      } ${data.selected ? "ring-2 ring-focus" : data.cited ? "border-signal" : ""} ${data.dim ? "opacity-50" : ""}`}
      title={data.label}
    >
      <Handle type="target" position={Position.Top} className="!h-1 !w-1 !min-w-0 !border-0 !bg-transparent" isConnectable={false} />
      <KindMark kind={data.kind} locked={data.locked} />
      <span className="min-w-0">
        <span className="block truncate font-semibold text-ink">{data.label}</span>
        <span className="block truncate font-mono text-[10px] uppercase tracking-wide text-ink-3">
          {data.kindLabel}
          {data.spaceName ? `, ${data.spaceName}` : ""}
        </span>
      </span>
      <Handle type="source" position={Position.Bottom} className="!h-1 !w-1 !min-w-0 !border-0 !bg-transparent" isConnectable={false} />
    </div>
  );
}

const NODE_TYPES = { kg: KgNodeCard };

export function nodeLabel(n: ViewNode, t: ReturnType<typeof useT>): string {
  if (n.locked) return t("graph.locked.name", { kind: t(kindKeys(n.kind).one) });
  return n.name || n.id.split(":").pop() || n.id;
}

/** The neighbourhood of the answer, laid out around its seeds: the answer path highlighted, the locked nodes drawn
 * dashed as existing, a type filter hiding kinds. A node clicked opens in the detail panel. */
export function GraphCanvas({
  view,
  hidden,
  selected,
  spaceNames,
  onSelect,
}: {
  view: GraphView;
  hidden: ReadonlySet<Kind>;
  selected: string | null;
  spaceNames: Map<string, string>;
  onSelect: (id: string) => void;
}) {
  const { t, theme } = usePrefs();
  const placed = useMemo(() => layout(view), [view]);
  const { nodes, edges } = useMemo(() => {
    const shown = filterView(view, hidden);
    const cited = new Set(view.cites);
    const path = new Set(view.path);
    const anyPath = view.path.length > 0;
    const nodes: Node<KgNodeData>[] = shown.nodes.map((n) => {
      const p = placed.get(n.id) ?? { x: 0, y: 0 };
      return {
        id: n.id,
        type: "kg",
        position: { x: p.x, y: p.y },
        data: {
          ...n,
          cited: cited.has(n.id),
          selected: n.id === selected,
          dim: anyPath && !cited.has(n.id),
          label: nodeLabel(n, t),
          kindLabel: t(kindKeys(n.kind).one),
          spaceName: n.space ? (spaceNames.get(n.space) ?? n.space) : null,
        },
        ariaLabel: `${t(kindKeys(n.kind).one)}: ${nodeLabel(n, t)}`,
      };
    });
    const edges: Edge[] = shown.edges.map((e) => {
      const onPath = path.has(e.id);
      return {
        id: e.id,
        source: e.src,
        target: e.dst,
        label: e.rel,
        animated: false,
        style: {
          stroke: onPath ? "var(--signal)" : "var(--line-2)",
          strokeWidth: onPath ? 2.4 : 1.2,
          strokeDasharray: e.locked ? "5 4" : undefined,
        },
        labelStyle: { fill: "var(--ink-3)", fontSize: 10, fontFamily: "var(--font-mono)" },
        labelBgStyle: { fill: "var(--bg)" },
        data: { onPath, locked: e.locked },
      };
    });
    return { nodes, edges };
  }, [view, hidden, placed, selected, spaceNames, t]);

  return (
    <div className="h-full min-h-[420px] w-full" role="region" aria-label={t("graph.canvas.label")}>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={NODE_TYPES}
        onNodeClick={(_, n) => onSelect(n.id)}
        nodesConnectable={false}
        nodesDraggable
        fitView
        fitViewOptions={{ padding: 0.2 }}
        minZoom={0.2}
        proOptions={{ hideAttribution: true }}
        colorMode={theme === "light" ? "light" : "dark"}
      >
        <Background gap={24} color="var(--line)" />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}
