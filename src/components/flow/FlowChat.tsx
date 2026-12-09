"use client";

import { useEffect, useRef } from "react";
import { AgentComposer } from "@/components/ui/AgentComposer";
import { AgentAvatar, AgentName } from "@/components/ui/AgentMark";
import { Button } from "@/components/ui/Button";
import { EventLine } from "@/components/ui/EventLine";
import { useT } from "@/components/ui/PrefsProvider";
import { AGENTS, type AgentId } from "@/lib/design/agents";
import type { ChatItem } from "@/lib/video/thread";
import { answeredText } from "@/lib/model/answered";
import { usd, type FlowProposalView } from "./types";

const isAgent = (name: string): name is AgentId => AGENTS.some((a) => a.id === name);

/** The crew's side of the Flow: the chat of the campaign thread, and each open proposal as a card the person adds to
 * the canvas or drops. A proposal is drawn dashed on the canvas while it is the one in view. */
export function FlowChat({
  items,
  proposals,
  shown,
  busy,
  canAsk,
  onShow,
  onDecide,
  onSend,
}: {
  items: ChatItem[];
  proposals: FlowProposalView[];
  shown: string | null;
  busy: boolean;
  canAsk: boolean;
  onShow: (id: string) => void;
  onDecide: (id: string, action: "add" | "drop") => void;
  onSend: (text: string) => void | Promise<void>;
}) {
  const t = useT();
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [items.length, proposals.length]);
  const current = shown ?? proposals[0]?.id ?? null;

  return (
    <section aria-labelledby="flow-chat-title" className="flex h-full min-h-0 flex-col bg-panel">
      <div className="flex items-center justify-between gap-2 border-b border-line px-4 py-3">
        <h2 id="flow-chat-title" className="m-0 text-sm font-semibold">
          {t("flow.chat.title")}
        </h2>
        <span className="text-xs text-muted">{t("flow.chat.open", { count: proposals.length })}</span>
      </div>
      <div role="log" aria-live="polite" aria-label={t("flow.chat.log")} className="min-h-[200px] flex-1 space-y-4 overflow-y-auto px-4 py-4">
        {items.length === 0 && proposals.length === 0 && <p className="m-0 text-sm text-muted">{t("flow.chat.empty")}</p>}
        {items.map((m) =>
          m.role === "user" ? (
            <div key={m.id} className="ml-6 rounded-[10px] bg-panel-2 px-3 py-2 text-sm">
              <p className="m-0 text-xs font-semibold text-ink-2">{m.name}</p>
              <p className="m-0 mt-1 whitespace-pre-wrap">{m.text}</p>
            </div>
          ) : (
            <div key={m.id} className="flex gap-2.5">
              {isAgent(m.name) ? <AgentAvatar agent={m.name} /> : null}
              <div className="min-w-0 flex-1">
                {isAgent(m.name) ? <AgentName agent={m.name} strong /> : <p className="m-0 text-xs font-semibold">{m.name}</p>}
                {m.lines.length > 0 && (
                  <ul className="m-0 mt-1.5 list-none space-y-1 p-0">
                    {m.lines.map((l, i) => (
                      <li key={i}>
                        <EventLine event={{ agent: l.agent, tool: l.tool, summary: l.summary, result: l.result, resultTone: l.tone }} />
                      </li>
                    ))}
                  </ul>
                )}
                {m.text && <p className="m-0 mt-1.5 whitespace-pre-wrap text-sm">{m.text}</p>}
              </div>
            </div>
          ),
        )}
        {proposals.map((p) => {
          const agent = isAgent(p.agent) ? p.agent : "lead";
          const active = p.id === current;
          return (
            <article
              key={p.id}
              aria-label={t("flow.proposal.label")}
              className={`rounded-[12px] border border-dashed p-3 text-sm ${active ? "border-signal bg-signal-soft/40" : "border-line-2 bg-panel-2"}`}
            >
              <AgentName agent={agent} strong />
              <p className="m-0 mt-1.5 whitespace-pre-wrap">{p.message}</p>
              <p className="m-0 mt-1 text-xs text-ink-2">
                {t("flow.proposal.counts", { nodes: p.ops.add.nodes.length, edges: p.ops.add.edges.length + p.ops.remove.length, edits: p.ops.edit.length })}
              </p>
              <p className="m-0 mt-1 font-mono text-xs text-ink-2">{p.estimateUsd ? t("flow.proposal.cost", { cost: usd(p.estimateUsd) }) : t("flow.proposal.free")}</p>
              {p.by && (
                <p className={`m-0 mt-1 text-xs ${p.by.path === "model" ? "text-ink-2" : "text-warn"}`}>
                  {t("answer.label")}: {answeredText(p.by, t)}
                </p>
              )}
              <div className="mt-2.5 flex flex-wrap gap-2">
                {canAsk && (
                  <Button variant="primary" size="sm" disabled={busy} onClick={() => onDecide(p.id, "add")}>
                    {p.ops.add.nodes.length ? t("flow.proposal.add", { count: p.ops.add.nodes.length }) : t("flow.proposal.apply")}
                  </Button>
                )}
                {canAsk && (
                  <Button size="sm" disabled={busy} onClick={() => onDecide(p.id, "drop")}>
                    {t("flow.proposal.drop")}
                  </Button>
                )}
                {!active && (
                  <Button variant="quiet" size="sm" onClick={() => onShow(p.id)}>
                    {t("flow.proposal.show")}
                  </Button>
                )}
              </div>
            </article>
          );
        })}
        {busy && (
          <p className="m-0 text-sm text-muted" role="status">
            {t("flow.chat.working")}
          </p>
        )}
        <div ref={end} />
      </div>
      {canAsk && (
        <div className="border-t border-line px-3 py-3">
          <div className="mb-2 flex flex-wrap gap-2">
            {(["flow.chat.quickStarter", "flow.chat.quickReel", "flow.chat.quickAudit"] as const).map((k) => (
              <button key={k} type="button" onClick={() => void onSend(t(k))} disabled={busy} className="min-h-11 rounded-[10px] border border-line-2 px-3 text-sm font-semibold hover:bg-hover disabled:opacity-50">
                {t(k)}
              </button>
            ))}
          </div>
          <AgentComposer onSend={onSend} disabled={busy} placeholder={t("flow.chat.placeholder")} />
        </div>
      )}
    </section>
  );
}
