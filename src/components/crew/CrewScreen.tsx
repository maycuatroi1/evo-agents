"use client";

import type { AGUIEvent, Interrupt } from "@ag-ui/core";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/components/create/api";
import { AgentComposer } from "@/components/ui/AgentComposer";
import { AgentAvatar, AgentName } from "@/components/ui/AgentMark";
import { Button } from "@/components/ui/Button";
import { Chip, type ChipTone } from "@/components/ui/Chip";
import { usePrefs } from "@/components/ui/PrefsProvider";
import { WaitingCard } from "@/components/ui/WaitingCard";
import { AGENTS } from "@/lib/design/agents";
import type { MessageKey, Translate } from "@/lib/i18n";
import type { CrewRole } from "@/lib/crew/roles";
import { addressOf, agentDetail, crewSummary, crewTimeline, emptyFold, foldCrewEvent, ROLE_AGENT, type ChatItem, type CrewFold, type CrewSummary } from "@/lib/crew/timeline";
import { AgentPanel } from "./AgentPanel";
import { CrewBoard } from "./CrewBoard";
import { streamWhileVisible } from "@/components/ui/visibleStream";
import { clock, usd } from "./format";

// The Crew screen of one campaign: the conversation with the Lead beside the crew's hourly timeline, and the panel of
// the selected agent. Everything on it is folded from the campaign thread's AG-UI events, replayed from the first
// (`?after=0`) and followed live; the buttons stop and resume the whole crew, and the composers send a message to the
// Lead, to the agent a leading @handle names, or to the selected agent.

const TICK_MS = 15_000;

type Answer = { status: "resolved" | "cancelled"; payload?: Record<string, unknown> };

export function CrewScreen({ id, sop, canAct, hubReady }: { id: string; sop: string; canAct: boolean; hubReady: boolean }) {
  const { t, locale } = usePrefs();
  const fold = useRef<CrewFold>(emptyFold());
  const [, setVersion] = useState(0);
  const [now, setNow] = useState(() => Date.now());
  const [connected, setConnected] = useState<boolean | null>(null);
  const [selected, setSelected] = useState<CrewRole>("lead");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [sent, setSent] = useState("");

  useEffect(() => {
    let frame = 0;
    let last = 0;
    // A hidden tab lets go of its stream; shown again, it reads on after the last event it folded.
    const close = streamWhileVisible(() => {
      const source = new EventSource(`/api/campaigns/${encodeURIComponent(id)}/thread/stream?after=${last}`);
      source.onopen = () => setConnected(true);
      source.onerror = () => setConnected(false);
      source.onmessage = (m) => {
        const seq = Number(m.lastEventId) || 0;
        if (seq && seq <= last) return;
        try {
          foldCrewEvent(fold.current, JSON.parse(m.data) as AGUIEvent);
        } catch {
          return;
        }
        if (seq) last = seq;
        // Many events come at once on a replay: draw once a frame.
        if (!frame)
          frame = requestAnimationFrame(() => {
            frame = 0;
            setVersion((v) => v + 1);
            setNow(Date.now());
          });
      };
      return source;
    });
    const tick = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => {
      close();
      clearInterval(tick);
      if (frame) cancelAnimationFrame(frame);
    };
  }, [id]);

  const f = fold.current;
  const state = f.state;
  const summary = crewSummary(state);
  const timeline = useMemo(() => (state ? crewTimeline(f, now) : null), [f, state, now]);
  const detail = state ? agentDetail(f, selected, now) : null;
  const canRun = canAct && hubReady;

  async function act(action: NonNullable<CrewSummary["action"]>) {
    setBusy(true);
    setError("");
    try {
      if (action === "start") await api(`/api/campaigns/${id}/thread/runs`, { method: "POST", body: {} });
      else await api(`/api/campaigns/${id}/thread/crew`, { method: "POST", body: { action } });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function answer(answers: Record<string, Answer>) {
    setBusy(true);
    setError("");
    try {
      const resume = Object.entries(answers).map(([interruptId, a]) => ({ interruptId, status: a.status, ...(a.payload ? { payload: a.payload } : {}) }));
      await api(`/api/campaigns/${id}/thread/runs`, { method: "POST", body: { resume } });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function message(to: CrewRole, text: string) {
    setError("");
    setSent("");
    try {
      const out = await api<{ delivered: "live" | null }>(`/api/campaigns/${id}/thread/messages`, { method: "POST", body: { to, text } });
      const name = state?.agents[to]?.name ?? to;
      setSent(`${t("crew.chat.to", { agent: name })}: ${t(out.delivered === "live" ? "crew.note.live" : "crew.note.waiting")}`);
    } catch (e) {
      setError((e as Error).message);
      throw e;
    }
  }

  return (
    <div className="flex min-w-0 flex-1 flex-col">
      <header className="box-border flex min-h-14 flex-wrap items-center gap-x-4 gap-y-2.5 border-b border-line bg-panel px-[18px] py-2.5">
        <div className="min-w-0 flex-[1_1_280px]">
          <h1 className="m-0 text-[15px] font-semibold">{state?.campaign.title ?? " "}</h1>
          <div className="mt-0.5 text-xs text-ink-3">
            {state && state.crew.runs > 0 ? t("crew.subtitle", { sop, runs: state.crew.runs }) : t("crew.subtitle.none", { sop })}
          </div>
        </div>
        {summary && <StatusChip t={t} s={summary} />}
        {summary && <CostMeter t={t} s={summary} />}
        {summary?.action && (
          <Button variant={summary.action === "stop" ? "ghost" : "primary"} disabled={!canRun || busy} onClick={() => void act(summary.action!)}>
            {summary.action === "stop" ? (
              <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden>
                <rect x="6" y="6" width="12" height="12" rx="1.5" />
              </svg>
            ) : (
              <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden>
                <path d="M7 5v14l12-7z" />
              </svg>
            )}
            {t(summary.action === "stop" ? "crew.stop" : summary.action === "resume" ? "crew.resume" : "crew.start")}
          </Button>
        )}
      </header>

      <div aria-live="polite" className="empty:hidden">
        {connected === false && <p className="m-0 border-b border-line bg-warn-soft px-[18px] py-2 text-xs text-warn">{t("crew.reconnecting")}</p>}
        {!canAct && <p className="m-0 border-b border-line px-[18px] py-2 text-xs text-ink-3">{t("crew.viewer")}</p>}
        {canAct && !hubReady && <p className="m-0 border-b border-line px-[18px] py-2 text-xs text-warn">{t("crew.noHub")}</p>}
      </div>
      {error && (
        <p role="alert" className="m-0 border-b border-line bg-bad-soft px-[18px] py-2 text-xs text-bad">
          {error}
        </p>
      )}

      {!state || !timeline ? (
        <p className="m-0 p-6 text-sm text-ink-3" role="status">
          {t("crew.loading")}
        </p>
      ) : (
        <div className="flex flex-1 flex-wrap items-stretch">
          <section aria-label={t("crew.chat.label")} className="flex min-w-0 flex-[1_1_360px] flex-col border-r border-line">
            <Conversation fold={f} t={t} locale={locale} />
            <div className="flex flex-col gap-3 px-5 pb-3">
              {summary && summary.interrupts.length > 0 && (
                <Interrupts key={summary.interrupts.map((i) => i.id).join()} id={id} interrupts={summary.interrupts} fold={f} t={t} disabled={!canRun || busy} onAnswer={answer} />
              )}
            </div>
            <div className="mt-auto border-t border-line px-5 py-3">
              <AgentComposer
                placeholder={t("crew.composer.placeholder")}
                quick={AGENTS.filter((a) => a.id !== "lead").map((a) => `@${a.handle}`)}
                note={t("crew.composer.note")}
                disabled={!canRun}
                onSend={async (text) => {
                  const to = addressOf(text, AGENTS);
                  await message(to.to, to.text).catch(() => {});
                }}
              />
              <p aria-live="polite" className="m-0 mt-1.5 min-h-4 text-xs text-ink-3">
                {sent}
              </p>
            </div>
          </section>
          <CrewBoard timeline={timeline} now={now} selected={selected} onSelect={setSelected} />
          {detail && <AgentPanel key={selected} detail={detail} canMessage={canRun} onMessage={(text) => message(selected, text)} />}
        </div>
      )}
    </div>
  );
}

function StatusChip({ t, s }: { t: Translate; s: CrewSummary }) {
  const tone: ChipTone = s.status === "running" ? "signal" : s.status === "waiting" ? "warn" : s.status === "failed" ? "bad" : s.status === "done" ? "ok" : "neutral";
  const text =
    s.stopReason === "cost_cap" && s.status === "stopped"
      ? t("crew.status.costCap")
      : s.stopReason === "budget" && s.status === "stopped"
        ? t("crew.status.budget")
        : s.status === "running" || (s.status === "waiting" && s.working > 0)
        ? t("crew.status.working", { working: s.working, waiting: s.waiting })
        : t(`crew.status.${s.status}` as MessageKey);
  return (
    <span aria-live="polite">
      <Chip tone={tone} dot>
        {text}
      </Chip>
    </span>
  );
}

function CostMeter({ t, s }: { t: Translate; s: CrewSummary }) {
  // Until a run reports a cost, 0 is not a real figure: say it is not known.
  const spent = s.costKnown ? usd(s.spentUsd) : t("crew.cost.unknown");
  const share = s.share ?? 0;
  const bar = share >= 1 ? "bg-bad" : share >= 0.8 ? "bg-warn" : "bg-ink-2";
  return (
    <div className="flex w-[170px] flex-col gap-1">
      <div className="flex justify-between font-mono text-[11px] text-ink-3">
        <span>{t("crew.cost").toUpperCase()}</span>
        <span className="text-ink-2">
          {!s.costKnown && s.capUsd === null ? spent : s.capUsd === null ? t("crew.cost.noCap", { spent }) : t("crew.cost.of", { spent, cap: usd(s.capUsd) })}
        </span>
      </div>
      {s.capUsd !== null && (
        <div
          role="meter"
          aria-label={s.costKnown ? t("crew.cost.label", { spent, cap: usd(s.capUsd) }) : t("crew.cost.unknownOf", { cap: usd(s.capUsd) })}
          aria-valuemin={0}
          aria-valuemax={s.capUsd}
          aria-valuenow={Math.min(s.spentUsd, s.capUsd)}
          className="h-1 rounded-sm bg-line"
        >
          <div className={`h-1 rounded-sm ${bar}`} style={{ width: `${Math.round(share * 100)}%` }} />
        </div>
      )}
    </div>
  );
}

function agentOf(role: CrewRole) {
  return ROLE_AGENT[role];
}

function Conversation({ fold, t, locale }: { fold: CrewFold; t: Translate; locale: string }) {
  const s = fold.state!;
  const end = useRef<HTMLLIElement>(null);
  const count = fold.chat.length;
  useEffect(() => {
    end.current?.scrollIntoView({ block: "nearest" });
  }, [count]);
  const agents = new Set(Object.values(s.tasks).map((x) => x.role)).size;
  const name = (r: CrewRole) => s.agents[r]?.name ?? r;
  return (
    <ol role="log" className="m-0 flex max-h-[70vh] list-none flex-col gap-3.5 overflow-y-auto px-5 pb-3 pt-[18px]">
      <li className="rounded-xl border border-line bg-panel p-3">
        <div className="mb-2 flex flex-wrap items-center gap-2 text-[13px]">
          <AgentName agent="lead" strong />
          <span className="text-ink-2">
            {t("crew.chat.plan", { tasks: s.order.length, agents })}
            {s.crew.capUsd ? `, ${t("crew.chat.planCap", { cap: usd(s.crew.capUsd) })}` : ""}
          </span>
        </div>
        <ol className="m-0 flex list-none flex-col gap-1 p-0 text-[13px]">
          {s.order.map((k, i) => {
            const task = s.tasks[k]!;
            return (
              <li key={k} className="grid grid-cols-[20px_minmax(0,1fr)_auto] items-baseline gap-2">
                <span className="font-mono text-[11px] text-ink-3">{i + 1}</span>
                <span className="min-w-0 truncate">
                  {task.title} <span className="text-ink-3">, {name(task.role)}</span>
                </span>
                <span className={`text-xs ${task.status === "done" ? "text-ok" : task.status === "blocked" ? "text-warn" : task.status === "failed" ? "text-bad" : task.status === "running" ? "text-signal-ink" : "text-ink-3"}`}>
                  {t(`crew.task.${task.status}` as MessageKey)}
                </span>
              </li>
            );
          })}
        </ol>
      </li>
      {count === 0 && <li className="text-[13px] text-ink-3">{t("crew.chat.empty")}</li>}
      {fold.chat.map((c) => (
        <ChatLine key={`${c.kind}-${c.id}`} item={c} t={t} locale={locale} name={name} />
      ))}
      <li ref={end} aria-hidden className="h-0" />
    </ol>
  );
}

function ChatLine({ item: c, t, locale, name }: { item: ChatItem; t: Translate; locale: string; name: (r: CrewRole) => string }) {
  const time = clock(locale, c.at);
  if (c.kind === "message") {
    if (c.from === "person") {
      return (
        <li className="ml-8 self-end rounded-xl border border-line-2 bg-panel-2 px-3 py-2.5">
          <div className="mb-1 text-[11px] text-ink-3">
            {c.name || t("crew.chat.you")}
            {c.to ? `, ${t("crew.chat.to", { agent: name(c.to) })}` : ""}, {time}
          </div>
          <div className="whitespace-pre-wrap text-[13px] leading-normal">{c.text}</div>
        </li>
      );
    }
    return (
      <li className="flex gap-2.5">
        <AgentAvatar agent={agentOf(c.from)} />
        <div className="min-w-0 flex-1">
          <div className="mb-1 text-[11px] text-ink-3">
            <span className="font-semibold text-ink">{name(c.from)}</span> {time}
          </div>
          <div className="max-h-60 overflow-y-auto whitespace-pre-wrap text-[13px] leading-normal">{c.text}</div>
        </div>
      </li>
    );
  }
  if (c.kind === "handoff") {
    return (
      <li className="flex items-center gap-2 font-mono text-[11px] text-ink-3">
        <span>{time}</span>
        <span>{t("crew.chat.handoff", { agent: name(c.role), task: c.task })}</span>
      </li>
    );
  }
  if (c.kind === "subagents") {
    return (
      <li className="flex items-center gap-2 font-mono text-[11px] text-ink-3">
        <span>{time}</span>
        <span>{t("crew.chat.subagents", { agent: name(c.role), count: c.count })}</span>
      </li>
    );
  }
  const text =
    c.event === "error"
      ? t("crew.chat.error", { message: c.message ?? c.code ?? "" })
      : t(c.event === "started" ? "crew.chat.started" : c.event === "waiting" ? "crew.chat.waiting" : c.event === "stopped" ? "crew.chat.stopped" : "crew.chat.done");
  return (
    <li className={`flex items-center gap-2 text-xs ${c.event === "error" ? "text-bad" : c.event === "waiting" ? "text-warn" : "text-ink-3"}`}>
      <span className="font-mono text-[11px]">{time}</span>
      <span>{text}</span>
    </li>
  );
}

function Interrupts({
  id,
  interrupts,
  fold,
  t,
  disabled,
  onAnswer,
}: {
  id: string;
  interrupts: Interrupt[];
  fold: CrewFold;
  t: Translate;
  disabled: boolean;
  onAnswer: (a: Record<string, Answer>) => Promise<void>;
}) {
  const [answers, setAnswers] = useState<Record<string, Answer>>({});
  const [redo, setRedo] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const s = fold.state!;
  const set = (key: string, a: Answer) => setAnswers((cur) => ({ ...cur, [key]: a }));
  const all = interrupts.every((i) => answers[i.id]);
  const choice = (i: Interrupt, label: string, a: Answer, primary = false) => {
    const on = answers[i.id]?.status === a.status && JSON.stringify(answers[i.id]?.payload ?? null) === JSON.stringify(a.payload ?? null);
    return (
      <Button key={label} variant={primary ? "primary" : "ghost"} size="sm" aria-pressed={on} disabled={disabled} onClick={() => set(i.id, a)} className={on ? "ring-2 ring-focus" : ""}>
        {label}
      </Button>
    );
  };
  return (
    <>
      {interrupts.map((i) => (
        <WaitingCard key={i.id} tone={i.reason === "approval" ? "signal" : "warn"}>
          <p className="m-0 text-[13px]">{i.message}</p>
          <div className="mt-2.5 flex flex-wrap gap-2">
            {i.reason === "approval" ? (
              <>
                {choice(i, t("crew.wait.approve"), { status: "resolved", payload: { approved: true, ...(note.trim() ? { note: note.trim() } : {}) } }, true)}
                {choice(i, t("crew.wait.redo"), { status: "resolved", payload: { approved: false, redo, ...(note.trim() ? { note: note.trim() } : {}) } })}
              </>
            ) : (
              <>
                {choice(i, t(i.reason === "angle_gate" ? "crew.wait.angle" : i.reason === "confirm_spend" ? "crew.wait.confirm" : "crew.wait.dlp"), { status: "resolved" }, true)}
                {choice(i, t("crew.wait.cancel"), { status: "cancelled" })}
                <a href={`/create/${id}`} className="self-center text-xs">
                  {t("crew.wait.openDesk")}
                </a>
              </>
            )}
          </div>
          {i.reason === "approval" && (
            <div className="mt-3 flex flex-col gap-2">
              <fieldset className="m-0 border-0 p-0">
                <legend className="mb-1 text-xs font-semibold text-ink-2">{t("crew.wait.redoPick")}</legend>
                <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs">
                  {s.order.map((k) => (
                    <label key={k} className="inline-flex items-center gap-1.5">
                      <input
                        type="checkbox"
                        checked={redo.includes(k)}
                        disabled={disabled}
                        onChange={(e) => {
                          const next = e.target.checked ? [...redo, k] : redo.filter((x) => x !== k);
                          setRedo(next);
                          if (answers[i.id]?.payload?.approved === false) set(i.id, { status: "resolved", payload: { approved: false, redo: next, ...(note.trim() ? { note: note.trim() } : {}) } });
                        }}
                      />
                      {s.tasks[k]!.title}
                    </label>
                  ))}
                </div>
              </fieldset>
              <label className="flex flex-col gap-1 text-xs font-semibold text-ink-2">
                {t("crew.wait.note")}
                <input type="text" value={note} disabled={disabled} onChange={(e) => setNote(e.target.value)} className="rounded-lg border bg-panel px-2 py-1.5 text-sm font-normal text-ink" />
              </label>
            </div>
          )}
        </WaitingCard>
      ))}
      <div className="flex items-center gap-3">
        <Button variant="primary" disabled={disabled || !all} onClick={() => void onAnswer(answers)}>
          {t("crew.wait.send")}
        </Button>
        {!all && <span className="text-xs text-ink-3">{t("crew.wait.pick")}</span>}
      </div>
    </>
  );
}
