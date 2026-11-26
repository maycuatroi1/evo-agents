"use client";

import { useId, useState, type FormEvent } from "react";
import { AgentShape } from "@/components/ui/AgentMark";
import { agentById } from "@/lib/design/agents";
import { Button } from "@/components/ui/Button";
import { usePrefs } from "@/components/ui/PrefsProvider";
import type { MessageKey } from "@/lib/i18n";
import type { AgentDetail, CeilingAxis } from "@/lib/crew/timeline";
import { clock, duration, laneText, pct, usd } from "./format";

// The selected agent: what it works on, the tools it called, its permission ceiling (what it may use, what is locked),
// its subagents, its tool calls, cost and time, and a message box that goes to this agent alone.

function Label({ children }: { children: string }) {
  return <h3 className="m-0 mb-2 font-mono text-[11px] font-normal uppercase tracking-[.06em] text-ink-3">{children}</h3>;
}

export function AgentPanel({
  detail,
  canMessage,
  onMessage,
}: {
  detail: AgentDetail;
  canMessage: boolean;
  onMessage: (text: string) => Promise<void>;
}) {
  const { t, locale } = usePrefs();
  const id = useId();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const axis = (c: CeilingAxis) => t(`crew.axis.${c.axis}` as MessageKey);

  async function send(e: FormEvent) {
    e.preventDefault();
    const value = text.trim();
    if (!value || busy) return;
    setBusy(true);
    try {
      await onMessage(value);
      setText("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <aside aria-label={t("crew.agent.label")} className="box-border flex min-w-0 flex-[1_1_300px] flex-col gap-4 border-l border-line bg-panel p-[18px]">
      <div className="flex items-center gap-3">
        <span aria-hidden className="flex h-11 w-11 flex-none items-center justify-center rounded-xl border border-line-2 bg-panel-2">
          <AgentShape agent={detail.agent} size={20} />
        </span>
        <div className="min-w-0">
          <h2 className="m-0 text-[17px] font-semibold">{detail.name}</h2>
          <div className="text-xs text-ink-3">{t(`crew.role.${detail.role}` as MessageKey)}</div>
        </div>
      </div>
      <p aria-live="polite" className="m-0 rounded-[10px] border border-line bg-panel-2 px-3 py-2.5 text-[13px] leading-normal">
        {laneText(t, detail.status)}
        {detail.status.kind === "running" && !detail.status.progress ? `, ${t("crew.progress.unknown")}` : ""}
      </p>

      <div>
        <Label>{t("crew.agent.tools")}</Label>
        {detail.tools.length ? (
          <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0">
            {detail.tools.map((x) => (
              <li
                key={x.name}
                title={x.errors ? t("crew.agent.toolErrors", { name: x.name, calls: x.calls, errors: x.errors }) : t("crew.agent.toolCount", { name: x.name, calls: x.calls })}
                className="rounded-md border border-line-2 px-[7px] py-[3px] font-mono text-[11px] text-ink-2"
              >
                {x.name} <span className="text-ink-3">{x.calls}</span>
                <span className="sr-only">
                  {x.errors ? t("crew.agent.toolErrors", { name: x.name, calls: x.calls, errors: x.errors }) : t("crew.agent.toolCount", { name: x.name, calls: x.calls })}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="m-0 text-[13px] text-ink-3">{t("crew.agent.noTools")}</p>
        )}
        {detail.toolsPartial && <p className="m-0 mt-1.5 text-xs text-ink-3">{t("crew.agent.toolsPartial")}</p>}
      </div>

      <div>
        <Label>{t("crew.agent.ceiling")}</Label>
        <ul className="m-0 flex list-none flex-col gap-[7px] p-0 text-[13px]">
          {detail.allowed.map((c) => (
            <li key={c.axis} className="flex items-start gap-2">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" role="img" aria-label={t("crew.agent.allowed")} className="mt-0.5 flex-none text-ok">
                <path d="M20 6 9 17l-5-5" />
              </svg>
              <span>
                {axis(c)}: <span className="font-mono text-xs text-ink-2">{c.allow === "all" ? t("crew.agent.any") : (c.allow as string[]).join(", ")}</span>
              </span>
            </li>
          ))}
          {detail.locked.map((c) => (
            <li key={c.axis} className="flex items-start gap-2 text-ink-3">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" role="img" aria-label={t("crew.agent.locked")} className="mt-0.5 flex-none">
                <rect x="4" y="11" width="16" height="10" rx="2" />
                <path d="M8 11V7a4 4 0 0 1 8 0v4" />
              </svg>
              <span>
                {axis(c)}: {t("crew.agent.locked").toLowerCase()}
              </span>
            </li>
          ))}
        </ul>
      </div>

      <div>
        <Label>{t("crew.agent.subagents")}</Label>
        {detail.subagents.length ? (
          <ul className="m-0 flex list-none flex-col gap-2 p-0 text-xs">
            {detail.subagents.map((s) => {
              const n = pct(s.progress);
              return (
                <li key={s.id} className="grid grid-cols-[minmax(0,1fr)_80px_auto] items-center gap-2">
                  <span className="truncate">{s.name}</span>
                  {n === null ? (
                    <span className="text-ink-3">{t(s.running ? "crew.agent.subRunning" : "crew.agent.subDone")}</span>
                  ) : (
                    <span role="progressbar" aria-label={s.name} aria-valuemin={0} aria-valuemax={100} aria-valuenow={n} className="h-1 rounded-sm bg-line">
                      <span className="block h-1 rounded-sm" style={{ width: `${n}%`, background: `var(--${agentById(detail.agent).color})` }} />
                    </span>
                  )}
                  <span className="text-right font-mono text-ink-2">{n === null ? s.toolCalls : `${n}%`}</span>
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="m-0 text-[13px] text-ink-3">{t("crew.agent.noSubagents")}</p>
        )}
      </div>

      <dl className="m-0 grid grid-cols-3 gap-2 border-t border-line pt-3">
        {(
          [
            ["crew.agent.calls", String(detail.toolCalls)],
            ["crew.agent.cost", `${usd(detail.costUsd)} USD`],
            ["crew.agent.time", duration(t, detail.durationMs)],
          ] as const
        ).map(([k, v]) => (
          <div key={k} className="min-w-0">
            <dt className="font-mono text-[11px] uppercase tracking-[.06em] text-ink-3">{t(k)}</dt>
            <dd className="m-0 mt-1 font-mono text-sm text-ink">{v}</dd>
          </div>
        ))}
      </dl>

      {detail.tasks.length > 0 && (
        <div>
          <Label>{t("crew.agent.tasks")}</Label>
          <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[13px]">
            {detail.tasks.map((x) => (
              <li key={x.key} className="flex justify-between gap-2">
                <span className="min-w-0 truncate">{x.title}</span>
                <span className={`flex-none text-xs ${x.status === "done" ? "text-ok" : x.status === "blocked" ? "text-warn" : x.status === "failed" ? "text-bad" : "text-ink-3"}`}>
                  {t(`crew.task.${x.status}` as MessageKey)}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {detail.notes.length > 0 && (
        <div>
          <Label>{t("crew.agent.notes")}</Label>
          <ul className="m-0 flex list-none flex-col gap-2 p-0 text-[13px]">
            {detail.notes.slice(-5).map((n) => (
              <li key={n.id} className="rounded-lg border border-line px-2.5 py-2">
                <div className="mb-1 text-[11px] text-ink-3">
                  {n.from}, {clock(locale, n.at)}, {t(n.delivered === "live" ? "crew.note.live" : n.delivered === "prompt" ? "crew.note.prompt" : "crew.note.waiting")}
                </div>
                <div className="whitespace-pre-wrap">{n.text}</div>
              </li>
            ))}
          </ul>
        </div>
      )}

      <form onSubmit={send} className="mt-auto flex flex-col gap-2">
        <label htmlFor={`${id}-msg`} className="text-xs font-semibold text-ink-2">
          {t("crew.agent.message", { agent: detail.name })}
        </label>
        <textarea
          id={`${id}-msg`}
          rows={2}
          value={text}
          disabled={!canMessage || busy}
          placeholder={t("crew.agent.placeholder", { agent: detail.name })}
          onChange={(e) => setText(e.target.value)}
          className="w-full resize-y rounded-[10px] border bg-panel-2 px-2.5 py-2 text-sm text-ink"
        />
        <Button type="submit" variant="ghost" size="sm" disabled={!canMessage || busy || !text.trim()} className="self-end">
          {t("crew.agent.send")}
        </Button>
      </form>
    </aside>
  );
}
