"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "@/components/create/api";
import { Button } from "@/components/ui/Button";
import { Chip } from "@/components/ui/Chip";
import { ChoiceGroup } from "@/components/ui/ChoiceGroup";
import { useT } from "@/components/ui/PrefsProvider";
import { WaitingCard } from "@/components/ui/WaitingCard";
import type { MessageKey } from "@/lib/i18n";
import { NODE_KINDS, addEdge, edgeProblem, newNode, removeNode, type FlowGraph, type FlowNode, type NodeConfig, type NodeKind } from "@/lib/flow/graph";
import { FlowCanvas } from "./FlowCanvas";
import { FlowChat } from "./FlowChat";
import { FlowInspector } from "./FlowInspector";
import { FlowRuns } from "./FlowRuns";
import { FlowVersions } from "./FlowVersions";
import { KIND_COLOR, KIND_GLYPH, usd, type FlowViewData } from "./types";

type Tab = "canvas" | "runs" | "versions";
/** The pane a narrow screen shows: one at a time, the canvas by default. */
type Pane = "chat" | "canvas" | "node";

const SAVE_MS = 600;
const freshId = () => `n${crypto.randomUUID().replace(/-/g, "").slice(0, 12)}`;

/** The Flow screen of one campaign: the crew's chat with its proposals, the canvas of typed nodes, and the selected
 * node's inspector. The graph saves on its own after each change; a run goes through the server, which calls every
 * connector through governedCall after DLP and makes again only what a change reached. */
export function FlowEditor({ id }: { id: string }) {
  const t = useT();
  const [view, setView] = useState<FlowViewData | null>(null);
  const [graph, setGraph] = useState<FlowGraph | null>(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [proposal, setProposal] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("canvas");
  const [pane, setPane] = useState<Pane>("canvas");
  const revision = useRef(0);
  const latest = useRef<FlowGraph | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const inflight = useRef<Promise<void> | null>(null);

  const load = useCallback(async () => {
    try {
      const v = await api<FlowViewData>(`/api/campaigns/${id}/flow`);
      setView(v);
      revision.current = v.flow.revision;
      // A change still waiting to save stays on the canvas.
      if (!timer.current && !inflight.current) {
        setGraph(v.flow.graph);
        latest.current = v.flow.graph;
      }
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, [id]);
  useEffect(() => {
    void load();
  }, [load]);

  // A pending job or image check settles on the server; the screen asks again until none is left.
  const waiting = view ? Object.values(view.results).some((r) => r.status === "pending" || r.status === "waiting") : false;
  useEffect(() => {
    if (!waiting) return;
    const next = setTimeout(() => void load(), 5000);
    return () => clearTimeout(next);
  }, [waiting, view, load]);

  const save = useCallback(async () => {
    timer.current = null;
    const g = latest.current;
    if (!g) return;
    setSaving(true);
    const p = (async () => {
      try {
        const out = await api<{ revision: number; dropped: string[] }>(`/api/campaigns/${id}/flow`, { method: "PATCH", body: { revision: revision.current, graph: g } });
        revision.current = out.revision;
        if (out.dropped.length) setStatus(t("flow.busy.dropped", { count: out.dropped.length }));
      } catch (e) {
        setStatus(e instanceof ApiError && e.status === 409 ? t("flow.busy.conflict") : (e as Error).message);
      }
    })();
    inflight.current = p;
    await p;
    inflight.current = null;
    setSaving(false);
    if (!timer.current) await load();
  }, [id, load, t]);

  const flush = useCallback(async () => {
    if (timer.current) {
      clearTimeout(timer.current);
      await save();
    } else if (inflight.current) await inflight.current;
  }, [save]);

  const change = useCallback(
    (fn: (g: FlowGraph) => FlowGraph, later = true) => {
      const g = latest.current;
      if (!g) return;
      const next = fn(g);
      latest.current = next;
      setGraph(next);
      if (!later) return;
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => void save(), SAVE_MS);
    },
    [save],
  );

  if (!view || !graph) {
    return (
      <p className="p-6 text-muted" role="status">
        {error || t("flow.loading")}
      </p>
    );
  }

  const editable = view.canEdit;
  const canRun = editable && view.campaign.hubProject;
  const node = graph.nodes.find((n) => n.id === selected) ?? null;
  const locks = graph.nodes.filter((n) => n.kind === "lock").length;
  const spent = view.runs.reduce((a, r) => a + r.costUsd, 0);

  async function act(label: string, fn: () => Promise<unknown>) {
    setBusy(true);
    setStatus(label);
    try {
      await flush();
      await fn();
      setStatus("");
    } catch (e) {
      setStatus((e as Error).message);
    } finally {
      setBusy(false);
      await load();
    }
  }

  const runFlow = () =>
    act(t("flow.busy.running"), async () => {
      const out = await api<{ status: string; made: number; costUsd: number }>(`/api/campaigns/${id}/flow/run`, { method: "POST", body: { revision: revision.current } });
      setStatus(t("flow.busy.ran", { made: out.made, cost: usd(out.costUsd) }));
    });

  function addKind(kind: NodeKind) {
    const at = graph!.nodes.length ? { x: Math.max(...graph!.nodes.map((n) => n.x)) + 260, y: Math.min(...graph!.nodes.map((n) => n.y)) } : { x: 0, y: 0 };
    const n = newNode(kind, freshId(), at, t(`flow.kind.${kind}` as MessageKey));
    change((g) => ({ ...g, nodes: [...g.nodes, n] }));
    setSelected(n.id);
  }

  function connect(from: string, to: string) {
    const problem = edgeProblem(latest.current!, from, to);
    if (problem) setStatus(problem);
    else change((g) => addEdge(g, from, to));
  }

  const patchNode = (nodeId: string, fn: (n: FlowNode) => FlowNode) => change((g) => ({ ...g, nodes: g.nodes.map((n) => (n.id === nodeId ? fn(n) : n)) }));

  const pane_ = (p: Pane) => `${pane === p ? "flex" : "hidden"} lg:flex`;

  return (
    <div className="flex min-h-[calc(100vh-56px)] flex-col">
      <div className="flex flex-wrap items-center gap-2.5 border-b border-line bg-panel px-4 py-2.5">
        <div className="min-w-0 flex-1 basis-[180px]">
          <p className="m-0 truncate text-xs text-muted">
            {t("flow.title")}, {view.campaign.space}
          </p>
          <h1 className="m-0 truncate text-lg font-semibold">{view.campaign.title}</h1>
        </div>
        <Chip tone={locks ? "signal" : "neutral"}>{t("flow.header.locks", { count: locks })}</Chip>
        <Chip mono>{t("flow.header.spent", { cost: usd(spent) })}</Chip>
        <ChoiceGroup
          label={t("flow.tabs")}
          value={tab}
          options={[
            { value: "canvas", label: t("flow.tab.canvas") },
            { value: "runs", label: t("flow.tab.runs", { count: view.runs.length }) },
            { value: "versions", label: t("flow.tab.versions", { count: view.versions.length }) },
          ]}
          onChange={setTab}
          size="sm"
        />
        {editable && (
          <Button variant="primary" disabled={busy || saving || !canRun || !graph.nodes.length} onClick={() => void runFlow()} title={canRun ? undefined : t("flow.noHub.title")} className="min-h-11">
            {view.stale.length ? t("flow.run.button", { count: view.stale.length, cost: usd(view.staleEstimateUsd) }) : t("flow.run.again")}
          </Button>
        )}
      </div>
      <p role="status" aria-live="polite" className="m-0 min-h-0 px-4 text-xs text-ink-2 empty:hidden [&:not(:empty)]:py-1.5">
        {saving ? t("flow.busy.saving") : status}
      </p>

      {!view.campaign.hubProject && (
        <div className="px-4 pt-3">
          <WaitingCard title={t("flow.noHub.title")}>{t("flow.noHub.body")}</WaitingCard>
        </div>
      )}

      {tab === "versions" ? (
        <FlowVersions versions={view.versions} campaignId={view.campaign.id} />
      ) : tab === "runs" ? (
        <FlowRuns runs={view.runs} />
      ) : (
        <>
          <div className="border-b border-line px-4 py-2 lg:hidden">
            <ChoiceGroup
              label={t("flow.panes")}
              value={pane}
              options={[
                { value: "chat", label: t("flow.pane.chat", { count: view.proposals.length }) },
                { value: "canvas", label: t("flow.pane.canvas") },
                { value: "node", label: t("flow.pane.node") },
              ]}
              onChange={setPane}
              size="sm"
            />
          </div>
          <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)] lg:grid-cols-[300px_minmax(0,1fr)_320px]">
            <div className={`${pane_("chat")} min-h-[60vh] flex-col border-line lg:min-h-0 lg:border-r`}>
              <FlowChat
                items={view.chat}
                proposals={view.proposals}
                shown={proposal}
                busy={busy}
                canAsk={!!canRun}
                onShow={(p) => {
                  setProposal(p);
                  setPane("canvas");
                }}
                onDecide={(p, action) =>
                  void act(t(action === "add" ? "flow.busy.adding" : "flow.busy.dropping"), () => api(`/api/campaigns/${id}/flow/proposals/${p}`, { method: "POST", body: { action } }))
                }
                onSend={(text) => act(t("flow.chat.working"), () => api(`/api/campaigns/${id}/flow/chat`, { method: "POST", body: { text } }))}
              />
            </div>

            <div className={`${pane_("canvas")} min-h-[70vh] flex-col bg-stage lg:min-h-0`}>
              {editable && (
                <div role="toolbar" aria-label={t("flow.palette")} className="flex gap-1.5 overflow-x-auto border-b border-line bg-panel px-3 py-2">
                  {NODE_KINDS.map((k) => (
                    <button
                      key={k}
                      type="button"
                      onClick={() => addKind(k)}
                      className="inline-flex min-h-11 shrink-0 items-center gap-1.5 rounded-[10px] border border-line-2 px-2.5 text-xs font-semibold hover:bg-hover"
                      aria-label={t("flow.palette.add", { kind: t(`flow.kind.${k}` as MessageKey) })}
                    >
                      <span aria-hidden className="grid h-5 min-w-5 place-items-center rounded px-0.5 font-mono text-[9px] font-bold text-bg" style={{ background: KIND_COLOR[k] }}>
                        {KIND_GLYPH[k]}
                      </span>
                      {t(`flow.kind.${k}` as MessageKey)}
                    </button>
                  ))}
                </div>
              )}
              <div className="relative min-h-0 flex-1">
                {graph.nodes.length === 0 && !view.proposals.length && (
                  <div className="pointer-events-none absolute inset-0 z-10 grid place-items-center p-6 text-center">
                    <p className="m-0 max-w-[340px] text-sm text-ink-2">{t("flow.canvas.empty")}</p>
                  </div>
                )}
                <FlowCanvas
                  graph={graph}
                  view={view}
                  proposalId={proposal}
                  selected={selected}
                  editable={editable}
                  onSelect={(n) => {
                    setSelected(n);
                    if (n && window.matchMedia("(max-width: 1023px)").matches) setPane("node");
                  }}
                  onMove={(nodeId, x, y, done) => change((g) => ({ ...g, nodes: g.nodes.map((n) => (n.id === nodeId ? { ...n, x, y } : n)) }), done)}
                  onConnect={connect}
                  onRemoveEdges={(ids) => change((g) => ({ ...g, edges: g.edges.filter((e) => !ids.includes(e.id)) }))}
                />
              </div>
              <p className="m-0 border-t border-line bg-panel px-3 py-1.5 text-[11px] text-ink-3">
                {t("flow.footer", { nodes: graph.nodes.length, edges: graph.edges.length, cost: usd(view.estimateUsd) })}
              </p>
            </div>

            <aside aria-label={t("flow.inspector")} className={`${pane_("node")} min-h-[60vh] flex-col overflow-y-auto border-line bg-panel lg:min-h-0 lg:border-l`}>
              {node ? (
                <FlowInspector
                  key={node.id}
                  node={node}
                  view={view}
                  editable={editable}
                  onTitle={(title) => patchNode(node.id, (n) => ({ ...n, title }))}
                  onConfig={(patch: Partial<NodeConfig>) => patchNode(node.id, (n) => ({ ...n, config: { ...n.config, ...patch } }))}
                  onRemove={() => {
                    change((g) => removeNode(g, node.id));
                    setSelected(null);
                  }}
                />
              ) : (
                <p className="m-0 p-4 text-sm text-muted">{t("flow.inspector.none")}</p>
              )}
              <div className="mt-auto border-t border-line">
                <h2 className="m-0 px-4 pt-3 text-xs font-semibold text-ink-2">{t("flow.runs.last")}</h2>
                <FlowRuns runs={view.runs} compact />
              </div>
            </aside>
          </div>
        </>
      )}
    </div>
  );
}
