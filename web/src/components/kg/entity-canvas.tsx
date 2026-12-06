"use client";

import { useTranslations } from "next-intl";
import { useCallback, useMemo } from "react";

import { buildGraph, isCodeNode, type WorkingSet } from "@/lib/kg/entity-graph";

import SigmaCanvas from "./sigma-canvas";
import { useCanvasTheme } from "./use-canvas-theme";

export type EntityCanvasProps = {
  set: WorkingSet;
  selectedNode: string | null;
  selectedEdge: string | null;
  allEdgeLabels: boolean;
  centre: { id: string; nonce: number } | null;
  label: string;
  describedBy: string;
  onSelectNode: (id: string | null) => void;
  onSelectEdge: (id: string | null) => void;
  onExpand: (id: string) => void;
  onOpenCode: (id: string) => void;
};

export default function EntityCanvas({
  set,
  selectedNode,
  selectedEdge,
  allEdgeLabels,
  centre,
  label,
  describedBy,
  onSelectNode,
  onSelectEdge,
  onExpand,
  onOpenCode,
}: EntityCanvasProps) {
  const t = useTranslations("kg.explorer");
  const theme = useCanvasTheme();
  const graph = useMemo(() => buildGraph(set, theme), [set, theme]);
  const order = useMemo(
    () => [...set.nodes].sort((a, b) => b.docs - a.docs || a.name.localeCompare(b.name)).map((node) => node.id),
    [set.nodes],
  );
  const code = useCallback((id: string) => graph.hasNode(id) && isCodeNode(graph.getNodeAttributes(id)), [graph]);
  const select = useCallback(
    (id: string | null) => {
      if (id && code(id)) onOpenCode(id);
      else onSelectNode(id);
    },
    [code, onOpenCode, onSelectNode],
  );
  const activate = useCallback((id: string) => (code(id) ? undefined : onExpand(id)), [code, onExpand]);
  const describe = useCallback(
    (id: string) => {
      if (!graph.hasNode(id)) return null;
      const node = graph.getNodeAttributes(id);
      return node.isCode ? t("tipCode", { kind: node.kind }) : t("tipEntity", { kind: node.kind, count: node.docs });
    },
    [graph, t],
  );
  return (
    <SigmaCanvas
      graph={graph}
      theme={theme}
      layout="force"
      root={null}
      selected={selectedNode}
      selectedEdge={selectedEdge}
      allEdgeLabels={allEdgeLabels}
      order={order}
      centre={centre}
      describe={describe}
      label={label}
      describedBy={describedBy}
      testId="kg-entity-canvas"
      data={{ nodes: set.nodes.length, edges: set.edges.length, "code-nodes": set.codeNodes?.length ?? 0 }}
      onSelect={select}
      onActivate={activate}
      onSelectEdge={onSelectEdge}
    />
  );
}
