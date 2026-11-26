"use client";

import { useId, useState } from "react";
import { agentById, type AgentId } from "@/lib/design/agents";
import { AgentShape } from "./AgentMark";
import { useT } from "./PrefsProvider";

export interface AgentEvent {
  agent: AgentId;
  /** The tool or step, like brain.check. */
  tool: string;
  /** Its arguments in a few words. */
  summary?: string;
  /** The outcome at the right: "1 miss", "state: angle.score = 26". */
  result?: string;
  resultTone?: "neutral" | "warn" | "bad" | "ok";
  /** "0.8 s". */
  duration?: string;
  /** In, out and who ran it; when set the line opens to show it. */
  details?: string;
}

const TONE = { neutral: "text-ink-3", warn: "text-warn", bad: "text-bad", ok: "text-ok" } as const;

/** One tool call or step of an agent in a thread, in mono; opens to its details when it has some. */
export function EventLine({ event }: { event: AgentEvent }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const id = useId();
  const a = agentById(event.agent);
  const line = (
    <>
      <AgentShape agent={event.agent} size={10} />
      <span className="shrink-0 text-ink-2" title={t("events.by", { agent: a.name })}>
        {a.name}
      </span>
      <span className="text-ink">{event.tool}</span>
      {event.summary && <span className="min-w-0 truncate">{event.summary}</span>}
      {event.result && <span className={`ml-auto ${TONE[event.resultTone ?? "neutral"]}`}>{event.result}</span>}
      {event.duration && <span className={event.result ? "" : "ml-auto"}>{event.duration}</span>}
    </>
  );
  if (!event.details) {
    return <div className="flex items-center gap-2 px-2.5 font-mono text-xs text-ink-3">{line}</div>;
  }
  return (
    <div className="rounded-[10px] border border-line bg-panel">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((o) => !o)}
        className="flex w-full cursor-pointer items-center gap-2 rounded-[10px] px-2.5 py-2 text-left font-mono text-xs text-ink-2 transition-colors duration-150 hover:bg-hover"
      >
        {line}
      </button>
      <pre id={id} hidden={!open} className="m-0 whitespace-pre-wrap px-3 pb-3 pl-7 pt-1 font-mono text-xs leading-relaxed text-ink-2">
        {event.details}
      </pre>
    </div>
  );
}
