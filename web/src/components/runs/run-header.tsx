"use client";

import { ChevronRight, PanelRight } from "lucide-react";
import type { Route } from "next";
import Link from "next/link";
import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { type Liveness, useRunLiveness } from "@/components/status/liveness";
import { WaitPill } from "@/components/status/wait-pill";
import { Button } from "@/components/ui/button";
import { useNow } from "@/hooks/use-now";
import { percent, stepLabel } from "@/lib/plans";
import { useRuntimeName } from "@/lib/runtimes";
import { cn } from "@/lib/utils";

import { isSessionTurn } from "./chat-session";
import { ChatSessionHead } from "./chat-session-turns";
import { runTiming } from "./model";
import { isActiveState, type Run } from "./queries";
import { AsOwnerBadge } from "./run-access";
import { usePlanProgress } from "./run-plan-steps";
import { useGap } from "./run-timeline";
import { useRunWait } from "./run-wait";

function stateDuration(run: Run, now: number | null): number | null {
  if (run.state === "waiting" && run.waiting_since && now !== null) return Math.max(0, now - Date.parse(run.waiting_since));
  if (run.state === "parked" && run.parked_at && now !== null) return Math.max(0, now - Date.parse(run.parked_at));
  return runTiming(run, now).durationMs;
}

type QuietState = "leased" | "running" | "verifying";
const QUIET_STATES: ReadonlySet<string> = new Set<QuietState>(["leased", "running", "verifying"]);

export function useStatusLine(run: Run, wait = false, liveness: Liveness | null = null): string {
  const t = useTranslations("runs.detail.header");
  const tRuntime = useRuntimeName();
  const gap = useGap();
  const now = useNow(isActiveState(run.state));
  const ms = stateDuration(run, now);
  const duration = ms !== null ? gap(ms) : run.run_seconds > 0 ? gap(run.run_seconds * 1000) : "0s";
  // A run on a wait asks nobody: its line says how long it waits, not that it waits for an answer.
  const key = wait && (run.state === "waiting" || run.state === "parked") ? (`waitState.${run.state}` as const) : (`state.${run.state}` as const);
  const worker = run.worker ?? t("worker");
  // A run whose worker went quiet: "Running on <worker>, no event for 34m", in whole minutes.
  const quiet = liveness?.kind === "quiet" && QUIET_STATES.has(run.state) ? liveness : null;
  const sentence = quiet
    ? t(`quiet.${run.state as QuietState}`, { worker, duration: gap(Math.floor(quiet.ms / 60_000) * 60_000) })
    : t(key, { duration, worker, runtime: tRuntime(run.runtime) });
  return run.attempt > 1 ? t("attempt", { sentence, attempt: run.attempt, max: run.max_attempts }) : sentence;
}

export function RunHeader({
  run,
  sub,
  planHref,
  stepHref,
  details,
  buttons,
  menu,
  background = false,
}: {
  run: Run;
  sub: ReactNode;
  planHref: Route;
  stepHref: (key: string) => Route;
  details: ReactNode;
  buttons: ReactNode;
  menu: ReactNode;
  background?: boolean;
}) {
  const t = useTranslations("runs.detail.header");
  const tRun = useTranslations("runs.detail");
  const wait = useRunWait(run);
  const liveness = useRunLiveness(run, { background });
  const quiet = liveness?.kind === "quiet";
  const line = useStatusLine(run, wait !== null, liveness);
  const plan = run.kind === "plan";
  const { pending, counts, current } = usePlanProgress(run);
  return (
    // The controls wrap under the line when the width leaves them no room, so the page never scrolls sideways.
    <header className="flex min-w-0 flex-wrap items-start gap-x-3 gap-y-2" data-testid="run-header">
      <h1 className="sr-only">
        {tRun("title")} #{run.id}
      </h1>
      {isSessionTurn(run) ? <ChatSessionHead run={run} /> : null}
      <div className="flex min-h-8 min-w-0 flex-1 basis-60 flex-wrap items-center gap-x-4 gap-y-1 text-[13px] leading-5 text-muted-foreground">
        {plan ? (
          <span className="inline-flex max-w-full min-w-0 items-center gap-1 max-md:items-start">
            <Link href={planHref} className="shrink-0 rounded-xs hover:text-foreground hover:underline" data-testid="run-plan-link">
              {run.plan_id}
            </Link>
            {current ? (
              <>
                <ChevronRight className="size-3.5 shrink-0 text-fg-subtle max-md:mt-[3px]" aria-hidden="true" />
                <Link
                  href={stepHref(current.key)}
                  className="min-w-0 truncate rounded-xs font-medium text-foreground hover:underline max-md:line-clamp-2 max-md:whitespace-normal"
                  title={stepLabel(current) || current.key}
                  data-testid="run-current-step"
                >
                  {t("step", { key: current.key, title: stepLabel(current) || current.key })}
                </Link>
              </>
            ) : pending ? (
              // The step's place while the plan is read, so the line does not grow under the reader.
              <span className="ml-1 block h-3.5 w-40 max-w-full animate-pulse rounded-md bg-muted" data-testid="run-header-loading" />
            ) : null}
          </span>
        ) : sub ? (
          <span className="min-w-0 [overflow-wrap:anywhere]" data-slot="page-sub">
            {sub}
          </span>
        ) : null}
        {plan && counts ? (
          <>
            <span className="inline-flex shrink-0 items-center gap-2 tabular-nums" data-testid="run-progress">
              <span
                role="progressbar"
                aria-valuemin={0}
                aria-valuemax={counts.total}
                aria-valuenow={counts.done}
                aria-label={t("progressLabel")}
                className="h-1 w-16 overflow-hidden rounded-full bg-muted"
              >
                <span
                  className={cn("block h-full rounded-full", run.state === "done" ? "bg-success-solid" : "bg-running")}
                  style={{ width: `${percent(counts.done, counts.total)}%` }}
                />
              </span>
              <span data-testid="run-progress-text">{t("progressShort", { done: counts.done, total: counts.total })}</span>
            </span>
          </>
        ) : pending ? (
          <span className="block h-3.5 w-24 animate-pulse rounded-md bg-muted" />
        ) : null}
        {isActiveState(run.state) ? <AsOwnerBadge run={run} className="shrink-0" /> : null}
        {wait ? <WaitPill subject={wait.subject} className="max-w-full" data-testid="run-wait-pill" /> : null}
        <span
          className={cn("tabular-nums", wait ? null : quiet ? "text-attention" : STATE_TONE[run.state], !quiet && (run.state === "running" || run.state === "verifying") && "sr-only")}
          data-testid="run-status-line"
          data-quiet={quiet ? "true" : undefined}
        >
          {line}
        </span>
      </div>
      <div className="ml-auto flex max-w-full min-w-0 flex-wrap items-center justify-end gap-1">
        {details}
        {buttons}
        {menu}
      </div>
    </header>
  );
}

const STATE_TONE: Partial<Record<Run["state"], string>> = {
  waiting: "text-attention",
  parked: "text-attention",
  review: "text-attention",
  failed: "text-danger",
  lost: "text-danger",
};

export function DetailsToggle({ open, controls, onToggle }: { open: boolean; controls: string; onToggle: () => void }) {
  const t = useTranslations("runs.detail");
  return (
    <Button
      type="button"
      variant={open ? "secondary" : "ghost"}
      size="sm"
      aria-expanded={open}
      aria-controls={controls}
      onClick={onToggle}
      className="max-md:h-11 max-md:min-w-11"
      data-testid="run-details-open"
    >
      <PanelRight aria-hidden="true" />
      <span className="max-md:sr-only">{t("detailsToggle")}</span>
    </Button>
  );
}
