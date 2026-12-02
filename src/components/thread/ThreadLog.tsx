"use client";

import type { ReactNode } from "react";
import { agentById, type AgentId } from "@/lib/design/agents";
import type { Translate } from "@/lib/i18n";
import { isDirectionTask } from "@/lib/create/direction";
import { taskFormat, type ThreadItem, type ThreadView } from "@/lib/thread/timeline";
import { AgentAvatar } from "../ui/AgentMark";
import { Button } from "../ui/Button";
import { EventLine, type AgentEvent } from "../ui/EventLine";
import { useT } from "../ui/PrefsProvider";
import { AngleOptionsCard, ScoreCard, type Option } from "./cards";
import { FoldedMarkdown, Markdown } from "../ui/Markdown";
import { clock, formatLabel, kindLabel, stepLabel, levelLabel } from "./labels";

type Tool = Extract<ThreadItem, { kind: "tool" }>;

const obj = (v: unknown): Record<string, unknown> => (v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {});
const str = (v: unknown): string | null => (typeof v === "string" ? v : null);

function details(it: Tool): string {
  const out = `in  ${JSON.stringify(it.args ?? {}, null, 1)}\nout ${it.done ? JSON.stringify(it.result ?? null, null, 1) : "..."}`;
  return out.length > 2400 ? `${out.slice(0, 2400)}\n...` : out;
}

function findings(t: Translate, v: unknown): string {
  const list = Array.isArray(v) ? (v as { kind: string; count: number }[]) : [];
  return list.map((f) => `${kindLabel(t, f.kind)} x${f.count}`).join(", ");
}

/** The agent event line of a tool call: the desk's own in words, the hub's tools by name with their details. */
export function toolEvent(t: Translate, it: Tool): AgentEvent {
  const a = obj(it.args);
  const r = obj(it.result);
  const by = str(r.by);
  const base: AgentEvent = { agent: it.agent, tool: it.name.replace(/_/g, "."), details: details(it) };
  if (!it.done) return { ...base, result: t("event.working") };
  if (it.failed) return { ...base, result: t("event.failed"), resultTone: "bad" };
  switch (it.name) {
    case "step_saved":
      return { ...base, summary: stepLabel(t, a.step as never), result: by ? t("event.by", { name: by }) : undefined };
    case "angle_choice":
      return { ...base, summary: t("angle.chose", { key: String(a.chosen ?? "") }), result: by ? t("event.by", { name: by }) : undefined };
    case "dlp_send": {
      const f = findings(t, r.findings);
      if (r.blocked) return { ...base, summary: f, result: t("event.blocked"), resultTone: "bad" };
      return { ...base, summary: f || t("dlp.clean"), result: by ? t("event.sentBy", { name: by }) : undefined, resultTone: "ok" };
    }
    case "artifact_version":
      return { ...base, summary: `${formatLabel(t, String(a.format ?? ""))} v${String(a.version ?? "")}`, result: by ? t("event.by", { name: by }) : undefined };
    case "signoff":
      return {
        ...base,
        summary: `${levelLabel(t, String(a.tier ?? ""), typeof a.label === "string" ? a.label : null)}: ${a.decision === "approved" ? t("signoff.approved") : t("signoff.changes")}`,
        result: by ? t("event.by", { name: by }) : undefined,
        resultTone: a.decision === "approved" ? "ok" : "warn",
      };
    case "plan_tasks":
      return { ...base, summary: t("event.planned", { n: Array.isArray(a.tasks) ? a.tasks.length : Array.isArray(r.tasks) ? r.tasks.length : 0 }) };
    case "angle_gate":
      return { ...base, result: r.passed === false ? t("event.under") : undefined, resultTone: r.passed === false ? "warn" : "ok" };
    case "skill_read": {
      // The hub's tool for a skill's files: the line names the skill and the file the agent read, so a reviewer of
      // the thread sees which skills an agent used.
      const file = str(a.file);
      return { ...base, tool: "skill", summary: t("event.skill", { name: str(a.skill) ?? "?" }), result: file && file !== "SKILL.md" ? file : undefined, resultTone: "neutral" };
    }
    case "dlp_inspect": {
      const f = findings(t, r.findings);
      return { ...base, summary: f || t("dlp.clean"), result: r.blocked ? t("event.blocked") : undefined, resultTone: r.blocked ? "bad" : "neutral" };
    }
    default:
      return base;
  }
}

function Bubble({ agent, meta, children }: { agent: AgentId; meta?: string; children: ReactNode }) {
  return (
    <div className="flex gap-3">
      <AgentAvatar agent={agent} />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-2">
          <strong className="text-[13px] font-semibold">{agentById(agent).name}</strong>
          {meta && <span className="text-xs text-ink-3">{meta}</span>}
        </div>
        {children}
      </div>
    </div>
  );
}

export function StepDivider({ n, total, label }: { n: number; total: number; label: string }) {
  const t = useT();
  return (
    <div role="separator" aria-label={t("thread.stepOf", { n, total, step: label })} className="flex items-center gap-3 font-mono text-[11px] uppercase tracking-[.08em] text-ink-3">
      <span aria-hidden className="h-px flex-1 bg-line" />
      <span aria-hidden>{t("thread.stepOf", { n, total, step: label })}</span>
      <span aria-hidden className="h-px flex-1 bg-line" />
    </div>
  );
}

export interface LogProps {
  view: ThreadView;
  events: boolean;
  /** The angle as saved: the choice the option cards press. */
  chosen: string | null;
  /** The person may pick an option and use a task's output. */
  canEdit: boolean;
  /** The production steps are open: a task's output can become a version. */
  open: boolean;
  onPick: (key: string) => void;
  onUseTask: (key: string) => void;
  children?: ReactNode;
}

/** The thread's log, in order: dividers, messages, the angle's cards, agent events, then what waits on the person. */
export function ThreadLog({ view, events, chosen, canEdit, open, onPick, onUseTask, children }: LogProps) {
  const t = useT();
  const lastOptions = view.items.reduce((n, it, i) => (it.kind === "tool" && it.name === "angle_options" ? i : n), -1);
  const rows: ReactNode[] = [];
  view.items.forEach((it, i) => {
    switch (it.kind) {
      case "step":
        rows.push(<StepDivider key={it.id} n={it.n} total={it.total} label={stepLabel(t, it.step)} />);
        break;
      case "message":
        if (!it.text.trim()) break;
        if (it.role === "user") {
          rows.push(
            <div key={it.id} className="ml-auto flex max-w-[85%] flex-col items-end gap-1">
              <div className="text-xs text-ink-3">{it.author ?? t("thread.you")}</div>
              <div className="whitespace-pre-wrap rounded-xl rounded-tr-sm border border-line-2 bg-panel-2 px-3.5 py-2.5 text-sm leading-relaxed">{it.text}</div>
            </div>,
          );
        } else if (it.role === "reasoning") {
          if (events) {
            rows.push(
              <details key={it.id} className="ml-[42px] rounded-[10px] border border-line px-3 py-2 text-xs text-ink-2">
                <summary className="cursor-pointer font-mono">{t("thread.reasoning", { agent: agentById(it.agent).name })}</summary>
                <p className="mb-0 mt-2 whitespace-pre-wrap">{it.text}</p>
              </details>,
            );
          }
        } else {
          rows.push(
            <Bubble key={it.id} agent={it.agent}>
              <Markdown text={it.text} className="mt-1" />
            </Bubble>,
          );
        }
        break;
      case "tool": {
        const a = obj(it.args);
        const r = obj(it.result);
        if (it.name === "angle_options") {
          const options = (Array.isArray(a.options) ? a.options : []) as Option[];
          const live = i === lastOptions;
          rows.push(
            <Bubble key={it.id} agent="lead" meta={[str(r.by) ? t("angle.optionsBy", { name: str(r.by)! }) : "", clock(it.at)].filter(Boolean).join(", ")}>
              <p className="m-0 mt-1 text-sm leading-relaxed">{live ? t("angle.pick") : t("angle.earlier")}</p>
              <AngleOptionsCard options={options} chosen={live ? chosen : null} onPick={live && canEdit ? onPick : undefined} />
            </Bubble>,
          );
        } else if (it.name === "angle_score") {
          rows.push(
            <Bubble key={it.id} agent="lead" meta={clock(it.at)}>
              <ScoreCard
                scores={obj(a.scores) as Record<string, number>}
                notes={obj(a.notes) as Record<string, string>}
                chosen={str(a.chosen)}
                total={typeof r.total === "number" ? r.total : null}
                by={str(r.by)}
              />
            </Bubble>,
          );
        } else if (events || it.failed) {
          rows.push(<EventLine key={it.id} event={toolEvent(t, it)} />);
        }
        break;
      }
      case "task": {
        const task = view.state?.tasks?.[it.key];
        const title = task?.title ?? it.key;
        if (it.phase === "finished" && task?.status === "done" && task.output) {
          const format = taskFormat(task);
          rows.push(
            <Bubble key={it.id} agent={it.agent} meta={title}>
              <div className="mt-1">
                <FoldedMarkdown text={task.output} />
              </div>
              {canEdit && open && !isDirectionTask(it.key) && (
                <div className="mt-2">
                  <Button size="sm" onClick={() => onUseTask(it.key)}>
                    {t("task.use", { format: formatLabel(t, format) })}
                  </Button>
                </div>
              )}
            </Bubble>,
          );
        } else if (events) {
          rows.push(
            <EventLine
              key={it.id}
              event={{ agent: it.agent, tool: it.key, summary: title, result: it.phase === "started" ? t("task.started") : t("task.finished"), resultTone: it.phase === "finished" ? "ok" : "neutral" }}
            />,
          );
        }
        break;
      }
      case "run":
        if (it.outcome === "error") {
          rows.push(
            <p key={it.id} role="alert" className="m-0 rounded-[10px] border border-bad bg-bad-soft px-3 py-2 text-[13px] text-bad">
              {t("run.error", { message: it.message ?? "" })}
            </p>,
          );
        } else if (events && it.outcome !== "interrupt") {
          rows.push(<EventLine key={it.id} event={{ agent: "lead", tool: "run", result: t(it.outcome === "started" ? "run.started" : it.outcome === "cancelled" ? "run.cancelled" : "run.success") }} />);
        }
        break;
    }
  });
  return (
    <div role="log" aria-live="polite" aria-relevant="additions" className="flex flex-col gap-4">
      {rows.length === 0 && <p className="m-0 text-sm text-ink-3">{t("thread.empty")}</p>}
      {rows}
      {children}
    </div>
  );
}
