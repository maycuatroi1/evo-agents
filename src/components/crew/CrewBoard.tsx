"use client";

import { useRef, type KeyboardEvent } from "react";
import { AgentShape } from "@/components/ui/AgentMark";
import { agentById } from "@/lib/design/agents";
import { usePrefs } from "@/components/ui/PrefsProvider";
import type { MessageKey } from "@/lib/i18n";
import type { CrewRole } from "@/lib/crew/roles";
import type { Bar, BarKind, Timeline } from "@/lib/crew/timeline";
import { clock, laneText, laneTone, pct } from "./format";

// The crew's hourly timeline: one lane per agent, its tasks as bars, its subagents as child rows under it, the app's
// checks as ticks and a line for now. A lane's name is a button that selects the agent; arrow keys move between lanes.

const KIND: Record<BarKind, string> = {
  done: "border border-solid border-line-2 bg-panel-2 text-ink-2",
  running: "border border-solid border-signal bg-signal-soft text-ink",
  waiting: "border border-dashed border-warn bg-transparent text-warn",
  queued: "border border-dashed border-line-2 bg-transparent text-ink-3",
  failed: "border-2 border-solid border-bad bg-bad-soft text-bad",
  stopped: "border border-dotted border-line-2 bg-transparent text-ink-3",
};

const LEGEND: BarKind[] = ["done", "running", "waiting", "queued", "failed", "stopped"];
const legendKey = (k: BarKind) => `crew.legend.${k}` as MessageKey;
const taskKey = (k: BarKind) => `crew.task.${k === "queued" ? "pending" : k === "waiting" ? "blocked" : k}` as MessageKey;
const LANE_H = 58;
const CHILD_H = 26;
const share = (n: number) => `${(n * 100).toFixed(3)}%`;

export function CrewBoard({ timeline, now, selected, onSelect }: { timeline: Timeline; now: number; selected: CrewRole; onSelect: (r: CrewRole) => void }) {
  const { t, locale } = usePrefs();
  const buttons = useRef<Map<CrewRole, HTMLButtonElement>>(new Map());
  const roles = timeline.lanes.map((l) => l.role);
  const time = (at: number) => clock(locale, at);

  function onKey(e: KeyboardEvent<HTMLButtonElement>, role: CrewRole) {
    const i = roles.indexOf(role);
    const to = e.key === "ArrowDown" ? i + 1 : e.key === "ArrowUp" ? i - 1 : e.key === "Home" ? 0 : e.key === "End" ? roles.length - 1 : null;
    if (to === null) return;
    e.preventDefault();
    const next = roles[(to + roles.length) % roles.length]!;
    onSelect(next);
    buttons.current.get(next)?.focus();
  }

  function barText(b: Bar): string {
    const state = t(taskKey(b.kind));
    const n = pct(b.progress);
    const label = n === null ? b.label : `${b.label}, ${n}%`;
    return b.start === null
      ? t("crew.bar.untimed", { task: label, state })
      : t("crew.bar.timed", { task: label, state, from: time(b.start), to: time(b.end ?? now) });
  }

  const nowLine = <span aria-hidden className="absolute bottom-0 top-0 z-[2] w-0.5 bg-signal" style={{ left: share(timeline.now) }} />;
  const grid = (
    <>
      {timeline.hours.slice(1, -1).map((h) => (
        <span key={h.at} aria-hidden className="absolute bottom-0 top-0 w-px bg-line" style={{ left: share(h.left) }} />
      ))}
    </>
  );

  return (
    <section aria-labelledby="crew-board-title" className="flex min-w-0 flex-[999_1_560px] flex-col gap-3 px-5 py-[18px]">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <h2 id="crew-board-title" className="m-0 flex-[1_1_200px] text-[15px] font-semibold">
          {t("crew.board.title", { from: time(timeline.start), to: time(timeline.end) })}
        </h2>
        <ul className="m-0 flex list-none flex-wrap gap-3 p-0 text-xs text-ink-2">
          {LEGEND.map((k) => (
            <li key={k} className="inline-flex items-center gap-1.5">
              <span aria-hidden className={`inline-block h-3 w-5 rounded ${KIND[k]}`} />
              {t(legendKey(k))}
            </li>
          ))}
        </ul>
      </div>

      <div className="overflow-x-auto rounded-xl border border-line bg-panel">
        <div className="min-w-[640px]">
          <div className="grid grid-cols-[150px_minmax(0,1fr)] border-b border-line font-mono text-[11px] text-ink-3">
            <span className="border-r border-line px-3 py-2">{t("crew.board.agent")}</span>
            <span className="relative h-8" aria-hidden>
              {timeline.hours.map((h, i) => (
                <span
                  key={h.at}
                  className="absolute top-[9px]"
                  style={i === timeline.hours.length - 1 ? { right: 6 } : { left: `calc(${share(h.left)} + 6px)` }}
                >
                  {time(h.at)}
                </span>
              ))}
            </span>
          </div>

          {timeline.lanes.map((lane) => {
            const on = lane.role === selected;
            return (
              <div key={lane.role} className={`border-b border-line ${on ? "bg-panel-2" : ""}`}>
                <div className="grid grid-cols-[150px_minmax(0,1fr)]">
                  <button
                    type="button"
                    ref={(el) => {
                      if (el) buttons.current.set(lane.role, el);
                      else buttons.current.delete(lane.role);
                    }}
                    aria-pressed={on}
                    onClick={() => onSelect(lane.role)}
                    onKeyDown={(e) => onKey(e, lane.role)}
                    className="flex cursor-pointer flex-col justify-center gap-[3px] border-0 border-r border-solid border-line bg-transparent px-3 py-2 text-left transition-colors duration-150 hover:bg-hover"
                    style={{ minHeight: LANE_H }}
                  >
                    <span className="flex items-center gap-[7px] text-[13px] font-semibold">
                      <AgentShape agent={lane.agent} size={11} />
                      {lane.name}
                    </span>
                    <span className={`text-[11px] ${laneTone(lane.status)}`}>{laneText(t, lane.status)}</span>
                  </button>
                  <div className="relative" style={{ height: LANE_H }}>
                    {grid}
                    <ul className="m-0 list-none p-0">
                      {lane.bars.map((b) => (
                        <li
                          key={b.id}
                          title={barText(b)}
                          className={`absolute top-4 box-border h-[26px] overflow-hidden rounded-md ${KIND[b.kind]}`}
                          style={{ left: share(b.left), width: share(b.width) }}
                        >
                          {b.kind === "running" && b.progress && (
                            <span aria-hidden className="absolute bottom-0 left-0 top-0 bg-signal/25" style={{ width: `${pct(b.progress)}%` }} />
                          )}
                          <span aria-hidden className="relative block truncate px-[7px] text-[11px] font-medium leading-[24px]">
                            {b.label}
                            {b.kind === "running" && pct(b.progress) !== null ? `, ${pct(b.progress)}%` : ""}
                          </span>
                          <span className="sr-only">{barText(b)}</span>
                        </li>
                      ))}
                      {lane.ticks.map((k, i) => {
                        const label = t(k.flagged ? "crew.tick.flagged" : "crew.tick", { check: t(`crew.check.${k.name}` as MessageKey), task: k.task ?? "", time: time(k.at) });
                        return (
                          <li
                            key={`${k.at}-${i}`}
                            title={label}
                            className={`absolute w-[3px] rounded-sm ${k.flagged ? "top-3 h-[34px] bg-bad" : "top-[22px] h-[14px]"}`}
                            style={{ left: share(k.left), ...(k.flagged ? {} : { background: `var(--${agentById(lane.agent).color})` }) }}
                          >
                            <span className="sr-only">{label}</span>
                          </li>
                        );
                      })}
                    </ul>
                    {nowLine}
                  </div>
                </div>
                {lane.children.map((c) => {
                  const n = pct(c.progress);
                  const label = `${t("crew.child", { name: c.name })}, ${t(c.kind === "running" ? "crew.agent.subRunning" : "crew.agent.subDone")}${n === null ? "" : `, ${n}%`}`;
                  return (
                    <div key={c.id} className="grid grid-cols-[150px_minmax(0,1fr)]">
                      <span className="flex items-center gap-1.5 truncate border-r border-line py-1 pl-7 pr-3 text-[11px] text-ink-2" style={{ minHeight: CHILD_H }}>
                        <span aria-hidden className="text-ink-3">
                          ↳
                        </span>
                        <span className="truncate">{c.name}</span>
                      </span>
                      <div className="relative" style={{ height: CHILD_H }}>
                        {grid}
                        <div
                          title={label}
                          className={`absolute top-[7px] box-border h-3 overflow-hidden rounded ${c.kind === "running" ? KIND.running : KIND.done}`}
                          style={{ left: share(c.left), width: share(c.width) }}
                        >
                          {n !== null && <span aria-hidden className="absolute bottom-0 left-0 top-0 bg-signal/40" style={{ width: `${n}%` }} />}
                          <span className="sr-only">{label}</span>
                        </div>
                        {nowLine}
                      </div>
                    </div>
                  );
                })}
              </div>
            );
          })}

          <div className="grid grid-cols-[150px_minmax(0,1fr)] font-mono text-[11px] text-ink-3">
            <span />
            <span className="relative h-[26px]">
              <span className="absolute top-1.5 -translate-x-1/2 whitespace-nowrap text-signal-ink" style={{ left: share(timeline.now) }}>
                {t("crew.board.now", { time: time(now) })}
              </span>
            </span>
          </div>
        </div>
      </div>
      <p className="m-0 text-xs leading-normal text-ink-3">{t("crew.board.note")}</p>
    </section>
  );
}
