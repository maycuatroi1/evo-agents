"use client";

import { useEffect, useRef } from "react";
import { AGENTS, type AgentId } from "@/lib/design/agents";
import { AgentComposer } from "@/components/ui/AgentComposer";
import { AgentAvatar, AgentName } from "@/components/ui/AgentMark";
import { EventLine } from "@/components/ui/EventLine";
import { useT } from "@/components/ui/PrefsProvider";
import type { ChatItem } from "@/lib/video/thread";

const isAgent = (name: string): name is AgentId => AGENTS.some((a) => a.id === name);

/** The crew's chat on the cut: what the person asked, what each agent did through which tool, and the reply. */
export function VideoChat({
  items,
  busy,
  canAsk,
  onSend,
  onBuild,
  onVoice,
  note,
}: {
  items: ChatItem[];
  busy: boolean;
  canAsk: boolean;
  onSend: (text: string) => void | Promise<void>;
  onBuild: () => void;
  onVoice: () => void;
  note?: string;
}) {
  const t = useT();
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [items.length]);

  return (
    <section aria-labelledby="video-chat-title" className="flex min-h-0 flex-col border-line bg-panel lg:border-r">
      <div className="flex items-center justify-between gap-2 border-b border-line px-4 py-3">
        <h2 id="video-chat-title" className="m-0 text-sm font-semibold">
          {t("video.chat.title")}
        </h2>
        <span className="text-xs text-muted">{t("video.chat.count", { count: items.length })}</span>
      </div>
      <div role="log" aria-live="polite" aria-label={t("video.chat.log")} className="min-h-[200px] flex-1 space-y-4 overflow-y-auto px-4 py-4">
        {items.length === 0 && <p className="m-0 text-sm text-muted">{t("video.chat.empty")}</p>}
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
                        <EventLine
                          event={{
                            agent: l.agent,
                            tool: l.tool,
                            summary: l.summary,
                            result: l.result,
                            resultTone: l.tone,
                            duration: l.ms === undefined ? undefined : `${(l.ms / 1000).toFixed(1)} s`,
                          }}
                        />
                      </li>
                    ))}
                  </ul>
                )}
                {m.text && <p className="m-0 mt-1.5 whitespace-pre-wrap text-sm">{m.text}</p>}
              </div>
            </div>
          ),
        )}
        {busy && (
          <p className="m-0 text-sm text-muted" role="status">
            {t("video.chat.working")}
          </p>
        )}
        <div ref={end} />
      </div>
      {canAsk && (
        <div className="border-t border-line px-3 py-3">
          <div className="mb-2 flex flex-wrap gap-2">
            <button type="button" onClick={onBuild} disabled={busy} className="min-h-11 rounded-[10px] border border-line-2 px-3 text-sm font-semibold hover:bg-hover disabled:opacity-50">
              {t("video.chat.build")}
            </button>
            <button type="button" onClick={onVoice} disabled={busy} className="min-h-11 rounded-[10px] border border-line-2 px-3 text-sm font-semibold hover:bg-hover disabled:opacity-50">
              {t("video.chat.voice")}
            </button>
          </div>
          <AgentComposer onSend={onSend} disabled={busy} placeholder={t("video.chat.placeholder")} note={note} />
        </div>
      )}
    </section>
  );
}
