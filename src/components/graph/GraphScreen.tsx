"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import type { GraphView, KgEvent } from "@/lib/kg/explore";
import { KINDS, type Kind } from "@/lib/kg/kinds";
import { kindCounts } from "@/lib/kg/layout";
import { readSse } from "@/lib/kg/sse-read";
import { answeredText, type AnsweredBy } from "@/lib/model/answered";
import { Button } from "../ui/Button";
import { ToggleChip } from "../ui/Chip";
import { useT } from "../ui/PrefsProvider";
import { GraphCanvas, nodeLabel } from "./GraphCanvas";
import { KindMark, kindKeys } from "./kinds";
import { NodePanel } from "./NodePanel";

export interface GraphSpaceOption {
  slug: string;
  name: string;
  canSync: boolean;
}

interface LineEvent extends Partial<KgEvent> {
  key: string;
  tool: KgEvent["tool"];
  running: boolean;
}

interface Turn {
  id: number;
  question: string;
  events: LineEvent[];
  answer: string;
  cites: string[];
  error: string | null;
  running: boolean;
  /** The model's task run while it answers, then who answered: the model or the rule reader. */
  asking: string | null;
  by: AnsweredBy | null;
}

const TOOL_LINE: Record<string, KgEvent["tool"]> = { kg_search: "kg.search", kg_context: "kg.context", kg_node: "kg.node", kg_path: "kg.node" };
const SLOW_MS = 1200;

function EventRow({ e }: { e: LineEvent }) {
  const t = useT();
  return (
    <li className="flex items-center gap-2 font-mono text-[11px] text-ink-3">
      <span className={e.ok === false ? "text-bad" : "text-ink-2"}>{e.tool}</span>
      {e.summary && <span className="min-w-0 truncate">{e.summary}</span>}
      <span className={`ml-auto shrink-0 ${e.ok === false ? "text-bad" : ""}`}>{e.running ? t("graph.event.running") : e.result}</span>
      {!e.running && e.tool !== "access.filter" && (
        <span className="shrink-0">{e.cached ? t("graph.event.cached") : `${e.ms ?? 0} ms`}</span>
      )}
    </li>
  );
}

/** The Graph screen: a chat with the Graph agent on the left, the neighbourhood of its answer in the middle, the
 * selected node's details on the right. Every read goes through the BFF as the signed-in person. */
export function GraphScreen({ project, spaces }: { project: string; spaces: GraphSpaceOption[] }) {
  const t = useT();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [view, setView] = useState<GraphView | null>(null);
  const [busy, setBusy] = useState(false);
  const [slow, setSlow] = useState(false);
  const [hidden, setHidden] = useState<Set<Kind>>(new Set());
  const [selected, setSelected] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [sync, setSync] = useState<{ space: string; text: string; tone: "ok" | "bad" | "busy" } | null>(null);
  const seq = useRef(0);
  const spaceNames = useMemo(() => new Map(spaces.map((s) => [s.slug, s.name])), [spaces]);

  useEffect(() => {
    if (!busy) return setSlow(false);
    const timer = setTimeout(() => setSlow(true), SLOW_MS);
    return () => clearTimeout(timer);
  }, [busy]);

  const ask = useCallback(
    async (text: string, focus?: string) => {
      const id = ++seq.current;
      const update = (f: (turn: Turn) => Turn) => setTurns((all) => all.map((x) => (x.id === id ? f(x) : x)));
      setTurns((all) => [...all, { id, question: text, events: [], answer: "", cites: [], error: null, running: true, asking: null, by: null }]);
      setBusy(true);
      try {
        const res = await fetch("/api/graph/ask", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ question: focus ? "" : text, focus, project }),
        });
        if (!res.ok || !res.body) {
          const body = (await res.json().catch(() => ({}))) as { error?: string };
          throw new Error(body.error ?? String(res.status));
        }
        await readSse(res.body, (raw) => {
          const e = raw as { type: string; [k: string]: unknown };
          switch (e.type) {
            case "TOOL_CALL_START":
              update((x) => ({
                ...x,
                events: [...x.events, { key: String(e.toolCallId), tool: TOOL_LINE[String(e.toolCallName)] ?? "kg.node", running: true }],
              }));
              break;
            case "TOOL_CALL_RESULT": {
              const done = JSON.parse(String(e.content)) as KgEvent;
              update((x) => ({ ...x, events: x.events.map((l) => (l.key === e.toolCallId ? { ...l, ...done, key: l.key, running: false } : l)) }));
              break;
            }
            case "CUSTOM":
              if (e.name === "answer.asking") update((x) => ({ ...x, asking: String((e.value as { task?: unknown } | null)?.task ?? "") }));
              else if (e.name === "answer.path") update((x) => ({ ...x, asking: null, by: e.value as AnsweredBy }));
              else if (e.name === "kg.event") {
                const done = e.value as KgEvent;
                update((x) => ({ ...x, events: [...x.events, { ...done, key: `${id}-${done.id}`, running: false }] }));
              }
              break;
            case "STATE_SNAPSHOT": {
              const graph = (e.snapshot as { graph: GraphView }).graph;
              setView(graph);
              setSelected(focus && graph.nodes.some((n) => n.id === focus) ? focus : (graph.seeds[0] ?? null));
              update((x) => ({ ...x, cites: graph.cites }));
              break;
            }
            case "TEXT_MESSAGE_CONTENT":
              update((x) => ({ ...x, answer: x.answer + String(e.delta ?? "") }));
              break;
            case "RUN_ERROR":
              update((x) => ({ ...x, error: String(e.message ?? "") }));
              break;
          }
        });
      } catch (err) {
        update((x) => ({ ...x, error: err instanceof Error ? err.message : String(err) }));
      } finally {
        update((x) => ({ ...x, running: false, events: x.events.map((l) => ({ ...l, running: false })) }));
        setBusy(false);
      }
    },
    [project],
  );

  const submit = (ev: FormEvent) => {
    ev.preventDefault();
    const text = question.trim();
    if (!text || busy) return;
    setQuestion("");
    void ask(text);
  };

  const runSync = async (space: GraphSpaceOption) => {
    setSync({ space: space.slug, text: t("graph.syncing"), tone: "busy" });
    try {
      const res = await fetch(`/api/spaces/${encodeURIComponent(space.slug)}/graph/sync`, { method: "POST" });
      const body = (await res.json().catch(() => ({}))) as {
        written?: number;
        unchanged?: number;
        error?: string;
        message?: string;
        code?: string;
        access?: "revoked" | "not-revoked";
        notRevoked?: string[];
        staleAudience?: boolean;
      };
      // Someone who left the space still reads its graph: shown as such, never as a finished sync.
      if (body.access === "not-revoked") {
        const text = body.notRevoked?.length
          ? t("graph.accessNotRevoked", { logins: body.notRevoked.join(", ") })
          : t("graph.audienceStale");
        setSync({ space: space.slug, text, tone: "bad" });
        return;
      }
      if (body.code === "no-ops") {
        setSync({ space: space.slug, text: t("graph.noOps"), tone: "bad" });
        return;
      }
      if (!res.ok) throw new Error(body.message ?? body.error ?? String(res.status));
      setSync({ space: space.slug, text: t("graph.synced", { written: body.written ?? 0, unchanged: body.unchanged ?? 0 }), tone: "ok" });
    } catch (err) {
      setSync({ space: space.slug, text: t("graph.syncFailed", { message: err instanceof Error ? err.message : String(err) }), tone: "bad" });
    }
  };

  const counts = view ? kindCounts(view) : new Map<Kind, number>();
  const byId = useMemo(() => new Map((view?.nodes ?? []).map((n) => [n.id, n])), [view]);
  const toggle = (k: Kind) =>
    setHidden((h) => {
      const next = new Set(h);
      if (next.has(k)) next.delete(k);
      else next.add(k);
      return next;
    });
  const select = (id: string) => {
    if (byId.has(id)) setSelected(id);
    else void ask(id, id);
  };

  return (
    <div className={`grid h-[calc(100dvh-3.5rem)] min-h-[560px] grid-cols-1 ${selected ? "lg:grid-cols-[360px_1fr_340px]" : "lg:grid-cols-[360px_1fr]"}`}>
      <section aria-label={t("graph.chat.label")} className="flex min-h-0 flex-col border-r border-line bg-panel">
        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4" aria-live="polite">
          {turns.length === 0 && <p className="m-0 text-sm text-ink-3">{t("graph.chat.empty")}</p>}
          {turns.map((turn) => (
            <article key={turn.id} className="flex flex-col gap-2">
              <p className="m-0 text-[11px] font-semibold text-ink-3">{t("graph.you")}</p>
              <p className="m-0 rounded-[10px] bg-panel-2 px-3 py-2 text-sm">{turn.question}</p>
              {turn.events.length > 0 && (
                <div>
                  <p className="m-0 mb-1 font-mono text-[10px] uppercase tracking-wide text-ink-3">{t("graph.events")}</p>
                  <ul className="m-0 flex list-none flex-col gap-1 p-0">
                    {turn.events.map((e) => (
                      <EventRow key={e.key} e={e} />
                    ))}
                  </ul>
                </div>
              )}
              <p className="m-0 flex items-center gap-2 text-[11px] font-semibold text-ink-3">
                <KindMark kind="Agent" />
                {t("graph.agent")}
              </p>
              {turn.running && !turn.answer && (
                <p role="status" className="m-0 animate-pulse text-sm text-ink-2">
                  {t("graph.chat.thinking")} {slow && <span className="text-ink-3">{t("graph.chat.slow")}</span>}
                </p>
              )}
              {turn.running && !turn.answer && turn.asking && (
                <p role="status" className="m-0 text-xs text-ink-3">
                  {t("answer.asking", { task: turn.asking })}
                </p>
              )}
              {turn.answer && <p className="m-0 text-sm leading-relaxed text-ink">{turn.answer}</p>}
              {turn.by && (
                <p className={`m-0 text-[11px] ${turn.by.path === "model" ? "text-ink-3" : "text-warn"}`}>
                  {t("answer.label")}: {answeredText(turn.by, t)}
                </p>
              )}
              {turn.error && (
                <p role="alert" className="m-0 text-sm text-bad">
                  {t("graph.error", { message: turn.error })}
                </p>
              )}
              {turn.cites.length > 0 && (
                <div>
                  <p className="m-0 mb-1 font-mono text-[10px] uppercase tracking-wide text-ink-3">{t("graph.cites")}</p>
                  <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0">
                    {turn.cites.map((id) => {
                      const n = byId.get(id);
                      if (!n) return null;
                      return (
                        <li key={id}>
                          <button
                            type="button"
                            onClick={() => select(id)}
                            aria-pressed={selected === id}
                            className={`inline-flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition-colors duration-150 ${
                              selected === id ? "border-signal bg-signal-soft text-signal-ink" : "border-line-2 bg-transparent text-ink-2 hover:bg-hover"
                            }`}
                          >
                            <KindMark kind={n.kind} locked={n.locked} />
                            {nodeLabel(n, t)}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              )}
            </article>
          ))}
        </div>
        <form onSubmit={submit} className="flex gap-2 border-t border-line p-3">
          <label className="sr-only" htmlFor="graph-question">
            {t("graph.chat.label")}
          </label>
          <input
            id="graph-question"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            maxLength={500}
            placeholder={t("graph.chat.placeholder")}
            className="h-[38px] min-w-0 flex-1 rounded-[10px] border border-line-2 bg-bg px-3 text-sm"
          />
          <Button type="submit" variant="primary" disabled={busy || !question.trim()}>
            {t("graph.chat.send")}
          </Button>
        </form>
        {spaces.some((s) => s.canSync) && (
          <div className="flex flex-wrap items-center gap-2 border-t border-line px-3 py-2">
            {spaces
              .filter((s) => s.canSync)
              .map((s) => (
                <Button key={s.slug} size="sm" variant="quiet" disabled={sync?.tone === "busy"} onClick={() => void runSync(s)}>
                  {t("graph.sync.space", { space: s.name })}
                </Button>
              ))}
            {sync && (
              <span role="status" className={`text-xs ${sync.tone === "bad" ? "text-bad" : sync.tone === "ok" ? "text-ok" : "text-ink-3"}`}>
                {sync.text}
              </span>
            )}
          </div>
        )}
      </section>

      <section className="relative flex min-h-0 flex-col">
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2" role="group" aria-label={t("graph.filters")}>
          {KINDS.filter((k) => counts.has(k)).map((k) => (
            <ToggleChip key={k} pressed={!hidden.has(k)} onClick={() => toggle(k)} className="inline-flex items-center gap-1.5">
              <KindMark kind={k} />
              {t("graph.filter.chip", { kind: t(kindKeys(k).many), count: counts.get(k) ?? 0 })}
            </ToggleChip>
          ))}
          {view && (
            <span className="ml-auto flex items-center gap-3 font-mono text-[11px] text-ink-3">
              <span className="flex items-center gap-1.5">
                <span aria-hidden className="inline-block h-0.5 w-5 bg-signal" />
                {t("graph.legend.path")}
              </span>
              <span className="flex items-center gap-1.5">
                <span aria-hidden className="inline-block h-0 w-5 border-t-2 border-dashed border-line-2" />
                {t("graph.legend.locked")}
              </span>
            </span>
          )}
        </div>
        <div className="relative min-h-0 flex-1">
          {view && view.nodes.length > 0 ? (
            <GraphCanvas view={view} hidden={hidden} selected={selected} spaceNames={spaceNames} onSelect={select} />
          ) : (
            <p className="m-0 p-6 text-sm text-ink-3">{busy ? t("graph.canvas.loading") : t("graph.canvas.empty")}</p>
          )}
          {busy && view && (
            <p role="status" className="absolute left-4 top-3 m-0 rounded-full bg-panel px-3 py-1 text-xs text-ink-2 shadow">
              {t("graph.canvas.loading")}
            </p>
          )}
        </div>
      </section>

      {selected && (
        <NodePanel
          id={selected}
          fallback={byId.get(selected)}
          project={project}
          spaceNames={spaceNames}
          onSelect={select}
          onExplore={(id) => void ask(byId.get(id) ? nodeLabel(byId.get(id)!, t) : id, id)}
          onClose={() => setSelected(null)}
        />
      )}
    </div>
  );
}
