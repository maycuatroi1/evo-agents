"use client";

import { Activity, ChevronDown, CircleSlash, CircleX } from "lucide-react";
import { useTranslations } from "next-intl";
import { type ReactNode, useId, useState } from "react";

import { useMessageCards } from "@/components/message-cards";
import { useRunLiveness } from "@/components/status/liveness";
import { Button } from "@/components/ui/button";
import { useNow } from "@/hooks/use-now";
import { usePageVisible } from "@/hooks/use-page-visible";
import type { ChatProgress } from "@/lib/chats";
import { cn } from "@/lib/utils";

import { RetryTurn } from "./retry-turn";
import { type ChatTurn, type Clock, turnClock, turnLength, turnStart } from "./turn-model";

const AGENT = (chunks: ReactNode) => <span className="rounded-xs bg-brand/10 px-0.5 font-medium text-brand">{chunks}</span>;

/** A duration as the line says it: "45s", "2m 10s", "1h 5m". */
function useClockText(): (clock: Clock) => string {
  const t = useTranslations("chats.message.turn");
  return (clock) => t(clock.key, clock.values);
}

/**
 * The Activity button of a turn line and the run's compact trace it opens under the line, read once opened
 * (`message-cards.tsx`, `trace`). Nothing without a trace to show, or a project to read the run in. From 768 px down
 * the button is 44 px tall, as every control there.
 */
function TraceToggle({ project, runId, active }: { project: string | null; runId: number; active: boolean }) {
  const t = useTranslations("chats.message.turn");
  const Trace = useMessageCards().trace;
  const [open, setOpen] = useState(false);
  const id = useId();
  if (!Trace || !project) return null;
  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className="h-6 shrink-0 gap-1 px-1.5 text-xs text-muted-foreground"
        aria-expanded={open}
        aria-controls={id}
        aria-label={t("activityLabel", { id: runId })}
        onClick={() => setOpen((value) => !value)}
        data-testid="turn-activity"
      >
        <Activity aria-hidden="true" />
        {t("activity")}
        <ChevronDown aria-hidden="true" className={cn("transition-transform motion-reduce:transition-none", open && "rotate-180")} />
      </Button>
      {open ? (
        <div id={id} className="basis-full rounded-md border bg-card px-3 py-1" data-testid="turn-trace">
          <Trace project={project} runId={runId} active={active} />
        </div>
      ) : null}
    </>
  );
}

/**
 * The turn line of a run whose agent works (docs/hub.md, Group chats): "@reviewer working for 2m 10s: running tests",
 * its clock counting from the run's `started_at` in tabular figures, every second while the tab is in view, and what
 * the agent does now as the hub says it from its latest tool call. A run whose worker wrote nothing for
 * `QUIET_MINUTES` says so after it in the attention tone. The line is a polite status that a screen reader hears once,
 * "is working on it": the clock and the activity that change under it are hidden from it.
 */
export function WorkingLine({ item, project }: { item: ChatProgress; project: string | null }) {
  const t = useTranslations("chats.message.turn");
  const clockText = useClockText();
  const now = useNow(usePageVisible());
  const liveness = useRunLiveness({ state: "running", last_event_at: item.last_event_at ?? null, started_at: item.started_at ?? item.since });
  const duration = now === null ? "" : clockText(turnClock(now - turnStart(item)));
  const doing = item.activity;
  const activity = doing ? t(`intent.${doing.intent}`, { has: doing.object ? "yes" : "no", object: doing.object ?? "" }) : "";
  const quietMinutes = liveness?.kind === "quiet" ? Math.floor(liveness.ms / 60_000) : null;
  const rich = {
    handle: item.handle,
    duration,
    activity,
    agent: AGENT,
    clock: (chunks: ReactNode) => <span className="font-medium text-foreground tabular-nums">{chunks}</span>,
    doing: (chunks: ReactNode) => <span className="[overflow-wrap:anywhere]">{chunks}</span>,
  };
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1" data-testid="turn-line" data-run-id={item.run_id} data-state="working">
      <p role="status" className="flex min-w-0 items-start gap-2 text-xs leading-5 text-muted-foreground">
        <span className="relative mt-1.5 inline-flex size-2 shrink-0 rounded-full bg-running" aria-hidden="true">
          <span className="absolute inset-0 animate-live-ping rounded-full bg-running motion-reduce:animate-none" />
        </span>
        <span className="sr-only">{t("workingSpoken", { handle: item.handle })}</span>
        <span className="min-w-0" aria-hidden="true" data-testid="turn-line-text">
          {t.rich(doing ? "workingOn" : "working", rich)}
        </span>
        {quietMinutes !== null ? (
          <span className="shrink-0 font-medium text-attention" data-testid="turn-line-quiet">
            {t("quiet", { hours: Math.floor(quietMinutes / 60), minutes: quietMinutes % 60 })}
          </span>
        ) : null}
      </p>
      <TraceToggle project={project} runId={item.run_id} active />
    </div>
  );
}

/**
 * The hub's message that a run failed, was lost or was stopped, as the thread draws it in place of its bubble: one
 * compact line, "@reviewer failed after 40s: Rate limit", with the run's Activity. The bridges and Telegram carry the
 * message's own text.
 */
export function TurnEnd({ turn, project, chatId = null }: { turn: ChatTurn; project: string | null; chatId?: number | null }) {
  const t = useTranslations("chats.message.turn");
  const clockText = useClockText();
  const length = turnLength(turn);
  const after = length === null ? t("early") : t("after", { duration: clockText(turnClock(length)) });
  const key = turn.state === "failed" ? (turn.error ? "failed" : "failedBare") : turn.state === "lost" ? "lost" : "cancelled";
  const Icon = turn.state === "cancelled" ? CircleSlash : CircleX;
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1" data-testid="turn-end" data-run-id={turn.run_id} data-state={turn.state}>
      <p className="flex min-w-0 items-start gap-2 text-xs leading-5 text-muted-foreground">
        <Icon className={cn("mt-0.5 size-4 shrink-0", turn.state === "cancelled" ? "text-muted-foreground" : "text-danger")} aria-hidden="true" />
        <span className="min-w-0 [overflow-wrap:anywhere]">{t.rich(key, { handle: turn.handle, after, error: turn.error ?? "", agent: AGENT })}</span>
      </p>
      <TraceToggle project={project} runId={turn.run_id} active={false} />
      {chatId !== null && (turn.state === "failed" || turn.state === "lost") ? <RetryTurn chatId={chatId} runId={turn.run_id} /> : null}
    </div>
  );
}
