"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowRight, CircleDot, MessageCircleQuestionMark, Pause, Play, Server, Workflow } from "lucide-react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";
import { useId, useState } from "react";

import { useNow } from "@/components/kg/use-now";
import { stepHref } from "@/components/plans/links";
import { StatusBadge, useStatusText } from "@/components/status/status-badge";
import { WaitPill } from "@/components/status/wait-pill";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { browserApi } from "@/lib/api/browser";
import { type PlanStep, percent } from "@/lib/plans";
import { cn } from "@/lib/utils";
import { systemObserveHref } from "@/lib/systems-queries";
import { onlyWaits, waitSubject } from "@/lib/waits";

import { useCanDispatch, useViewer } from "./hooks";
import { activePlanRun, isCuratorPlan, type PlanRunLock, planRunLock, planRunPhase } from "./model";
import type { PlanRunOutcome, PlanTrace } from "./plan-run-choice";
import {
  decisionHref,
  IDLE_REFRESH_MS,
  isActiveState,
  LIVE_REFRESH_MS,
  openDecisionsQuery,
  planActiveRunsQuery,
  readyStepsQuery,
  type Run,
  runHref,
  runsQuery,
} from "./queries";


const PlanRunDialog = dynamic(() => import("./plan-run-dialog").then((module) => module.PlanRunDialog), { ssr: false });

const MARK = "inline-flex size-6 shrink-0 items-center justify-center rounded-full transition-colors hover:bg-surface-hover";

function PhaseMark({ phase, testId }: { phase: ReturnType<typeof planRunPhase>; testId: string }) {
  const paused = phase === "waiting" || phase === "parked" || phase === "review";
  const Icon = paused ? Pause : Play;
  return (
    <span className={cn("inline-flex", paused ? "text-attention" : "text-running")} data-testid={testId} data-phase={phase}>
      <Icon className="size-3.5 fill-current" aria-hidden="true" />
    </span>
  );
}

function PlanRunLink({ project, run }: { project: string; run: Run }) {
  const t = useTranslations("runs.planRun");
  const phase = planRunPhase(run.state);
  return (
    <Link
      href={runHref(project, run.id)}
      className={MARK}
      aria-label={t("listLink", { id: run.id, state: t(`phase.${phase}Long`) })}
      title={t("listLink", { id: run.id, state: t(`phase.${phase}Long`) })}
      data-testid="plan-run-link"
      data-run-id={run.id}
    >
      <PhaseMark phase={phase} testId="plan-run-phase" />
    </Link>
  );
}

function PlanTraceLink({ project, trace }: { project: string; trace: PlanTrace }) {
  const t = useTranslations("runs.planRun");
  const phase = planRunPhase(trace.state);
  return (
    <Link
      href={systemObserveHref(project, trace.system, trace.id)}
      className={MARK}
      aria-label={t("trace.listLink", { id: trace.id, system: trace.system, state: t(`phase.${phase}Long`) })}
      title={t("trace.listLink", { id: trace.id, system: trace.system, state: t(`phase.${phase}Long`) })}
      data-testid="plan-trace-link"
      data-trace-id={trace.id}
      data-system={trace.system}
    >
      <PhaseMark phase={phase} testId="plan-trace-phase" />
    </Link>
  );
}

export function planActivityLink(project: string, planId: string, trace: PlanTrace | null | undefined, runs: readonly Run[]) {
  const planRun = activePlanRun(runs, planId);
  if (planRun) return <PlanRunLink project={project} run={planRun} />;
  return trace ? <PlanTraceLink project={project} trace={trace} /> : null;
}
export const PlanTraceBanner = dynamic(() => import("./plan-trace-banner").then((module) => module.PlanTraceBanner), { ssr: false });
const CuratorBuildDialog = dynamic(() => import("./curator-build-dialog").then((module) => module.CuratorBuildDialog), { ssr: false });

export function usePlanActivity(project: string, planId: string, enabled = true) {
  const query = useQuery({ ...runsQuery(browserApi, project, planActiveRunsQuery(planId)), enabled });
  // The trace of a system the plan was handed to: polled often while it runs, seldom otherwise.
  const ready = useQuery({
    ...readyStepsQuery(browserApi, project, planId),
    enabled,
    refetchInterval: (state) => (state.state.data?.trace ? LIVE_REFRESH_MS : IDLE_REFRESH_MS),
  });
  const active = (query.data?.runs ?? []).filter((run) => run.plan_id === planId && isActiveState(run.state));
  const trace: PlanTrace | null = ready.data?.trace ?? null;
  // A failed read locks nothing: the hub decides again on the dispatch.
  return { query, active, planRun: activePlanRun(active, planId), trace, loaded: !query.isPending };
}

export function useLockText() {
  const t = useTranslations("runs.planRun.lock");
  const tState = useStatusText("run");
  return (lock: PlanRunLock | "loading"): string => {
    if (lock === "loading") return t("loading");
    if (lock.kind === "planRun") return t("planRun", { id: lock.id, state: tState(lock.state) });
    if (lock.kind === "stepRun") return t("stepRun", { id: lock.id, state: tState(lock.state), step: lock.step });
    if (lock.kind === "trace") return t("trace", { id: lock.id, system: lock.system });
    return t("noPending");
  };
}

export function RunPlanButton({
  project,
  planId,
  pending,
  runs,
  loaded,
  trace = null,
  onDispatched,
  size = "default",
  variant = "default",
  layout = "stack",
  testId = "run-plan",
}: {
  project: string;
  planId: string;
  pending: number;
  runs: readonly Pick<Run, "id" | "kind" | "plan_id" | "state" | "step_key">[];
  loaded: boolean;
  trace?: PlanTrace | null;
  onDispatched: (outcome: PlanRunOutcome) => void;
  size?: "sm" | "default";
  variant?: "default" | "outline";
  layout?: "stack" | "row";
  testId?: string;
}) {
  const t = useTranslations("runs.planRun");
  const ids = useId();
  const canDispatch = useCanDispatch(project);
  const lockText = useLockText();
  const [open, setOpen] = useState(false);
  const [opened, setOpened] = useState(false);
  if (!canDispatch) return null;
  const lock = loaded ? planRunLock(runs, planId, pending, trace) : "loading";
  const locked = lock !== null;
  const button = (
    <Button
      type="button"
      size={size}
      variant={variant}
      className="shrink-0 aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
      aria-disabled={locked || undefined}
      aria-describedby={locked ? `${ids}-lock` : undefined}
      onClick={() => {
        if (locked) return;
        setOpened(true);
        setOpen(true);
      }}
      data-testid={testId}
      data-locked={lock === null ? undefined : lock === "loading" ? "loading" : lock.kind}
    >
      <Play aria-hidden="true" />
      {t("button")}
    </Button>
  );
  // On a Curator's plan it asks the hub for the plan's Builder now, by the Curator's rules, instead of a plan run.
  const dialog = !opened ? null : isCuratorPlan(planId) ? (
    <CuratorBuildDialog project={project} planId={planId} open={open} onOpenChange={setOpen} onDispatched={onDispatched} />
  ) : (
    <PlanRunDialog project={project} planId={planId} open={open} onOpenChange={setOpen} onDispatched={onDispatched} />
  );
  if (layout === "row") {
    return (
      <>
        {locked ? (
          <Tooltip>
            <TooltipTrigger asChild>{button}</TooltipTrigger>
            <TooltipContent side="left">{lockText(lock)}</TooltipContent>
          </Tooltip>
        ) : (
          button
        )}
        {locked ? (
          <span id={`${ids}-lock`} className="sr-only" data-testid={`${testId}-lock`}>
            {lockText(lock)}
          </span>
        ) : null}
        {dialog}
      </>
    );
  }
  return (
    <div className="flex min-w-0 flex-col items-start gap-1 sm:items-end">
      {button}
      {locked ? (
        <p id={`${ids}-lock`} className="max-w-56 text-xs text-pretty text-muted-foreground sm:text-right" data-testid={`${testId}-lock`}>
          {lockText(lock)}
        </p>
      ) : null}
      {dialog}
    </div>
  );
}

const BANNER_TONE = {
  queued: "border-border bg-card",
  running: "border-running/30 bg-running-soft",
  waiting: "border-attention/30 bg-attention-soft",
  parked: "border-border bg-muted/60",
  review: "border-review/30 bg-review-soft",
} as const;

export function PlanRunBanner({ project, run, steps }: { project: string; run: Run; steps: readonly PlanStep[] }) {
  const t = useTranslations("runs.planRun.banner");
  const tPhase = useTranslations("runs.planRun.phase");
  const format = useFormatter();
  const ids = useId();
  const viewer = useViewer();
  const phase = planRunPhase(run.state);
  const decisions = useQuery({ ...openDecisionsQuery(browserApi, project, run.id), refetchInterval: LIVE_REFRESH_MS });
  const open = decisions.data?.decisions ?? [];
  const latest = open[0] ?? null;
  // A run whose open decisions are all waits asks nobody: neutral, its pill says what it waits for, no Answer button.
  const waits = (phase === "waiting" || phase === "parked") && onlyWaits(open);
  const now = useNow(phase === "waiting" || phase === "parked");
  const done = steps.filter((step) => step.group === "done").length;
  const total = steps.length;
  const working = steps.filter((step) => step.group === "in_progress");
  const owner = viewer?.login === run.dispatched_by;
  const since = phase === "waiting" ? run.waiting_since : phase === "parked" ? run.parked_at : null;
  const sinceText = since
    ? now === null
      ? format.dateTime(new Date(since), { dateStyle: "medium", timeStyle: "short" })
      : format.relativeTime(new Date(since), Math.max(now, Date.parse(since)))
    : null;
  const worker = run.worker ?? null;

  return (
    <section
      aria-labelledby={`${ids}-title`}
      className={cn("flex flex-col gap-3 rounded-md border p-4", waits ? "border-border bg-card" : BANNER_TONE[phase])}
      data-testid="plan-run-banner"
      data-run-id={run.id}
      data-phase={phase}
      data-waits={waits ? "true" : undefined}
    >
      <div className="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
        <div className="flex min-w-0 flex-col gap-1.5">
          <h2 id={`${ids}-title`} className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[15px] leading-[22px] font-semibold">
            <Workflow className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
            <span>{t("title", { id: run.id })}</span>
            {waits && latest ? (
              <WaitPill subject={waitSubject(latest.waiting_on, latest.wake_at ?? null)} data-testid="plan-run-wait" />
            ) : (
              <StatusBadge kind="run" status={phase} label={tPhase(`${phase}Long`)} data-testid="plan-run-phase" />
            )}
          </h2>
          <p className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-sm text-pretty text-muted-foreground" data-testid="plan-run-banner-worker">
            <Server className="size-3.5 shrink-0" aria-hidden="true" />
            <span className="min-w-0 [overflow-wrap:anywhere]">
              {worker
                ? t.rich("onWorker", { worker, login: run.dispatched_by, name: (chunks) => <span className="font-mono text-foreground">{chunks}</span> })
                : run.pinned_worker_id !== null
                  ? t("pinnedWaiting", { login: run.dispatched_by })
                  : t("noWorker", { login: run.dispatched_by })}
            </span>
          </p>
          {phase === "waiting" || phase === "parked" ? (
            <p className="text-sm text-pretty" data-testid="plan-run-banner-why">
              {waits
                ? t(phase === "parked" ? "waitParked" : "waitWaiting", { since: sinceText ?? "none" })
                : phase === "waiting"
                ? t(owner ? "waitingOwner" : "waitingOther", { since: sinceText ?? "none", login: run.dispatched_by })
                : t(owner ? "parkedOwner" : "parkedOther", { since: sinceText ?? "none", login: run.dispatched_by })}
            </p>
          ) : null}
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {latest && !waits ? (
            <Button asChild variant={phase === "waiting" || phase === "parked" ? "default" : "outline"}>
              <Link href={decisionHref(latest.id)} data-testid="plan-run-banner-decision">
                <MessageCircleQuestionMark aria-hidden="true" />
                {owner ? t("answer") : t("openDecision")}
                {open.length > 1 ? <span className="tabular-nums">({open.length})</span> : null}
              </Link>
            </Button>
          ) : null}
          <Button asChild variant="outline" className="bg-card">
            <Link href={runHref(project, run.id)} data-testid="plan-run-banner-link">
              {t("openRun", { id: run.id })}
              <ArrowRight aria-hidden="true" />
            </Link>
          </Button>
        </div>
      </div>
      {latest ? (
        <p className="line-clamp-2 text-sm text-pretty [overflow-wrap:anywhere]" data-testid="plan-run-banner-question">
          <span className="text-muted-foreground">{waits ? t("waitReason") : t("question")}</span> {latest.question}
        </p>
      ) : null}
      <div className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-sm">
          <span className="font-medium tabular-nums" data-testid="plan-run-banner-progress">
            {t("progress", { done, total })}
          </span>
          <span className="text-xs text-muted-foreground tabular-nums">{t("percent", { percent: percent(done, total) })}</span>
        </div>
        <div
          className="h-1.5 overflow-hidden rounded-full bg-border"
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={total}
          aria-valuenow={done}
          aria-label={t("progressLabel")}
        >
          <div className="h-full rounded-full bg-running transition-[width] duration-slow motion-reduce:transition-none" style={{ width: `${percent(done, total)}%` }} />
        </div>
        {working.length > 0 ? (
          <ul className="flex flex-col gap-1 text-sm" aria-label={t("inProgress")} data-testid="plan-run-banner-working">
            {working.map((step) => (
              <li key={step.key} className="flex min-w-0 items-start gap-1.5">
                <CircleDot className="mt-0.5 size-4 shrink-0 text-running" aria-hidden="true" />
                <span className="min-w-0 [overflow-wrap:anywhere]">
                  <span className="text-muted-foreground">{t("now")}</span>{" "}
                  <Link href={stepHref(project, run.plan_id, step.key)} className="text-brand underline-offset-4 hover:underline">
                    {t("step", { key: step.key, title: step.title ?? step.what?.split("\n")[0] ?? "" })}
                  </Link>
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-xs text-muted-foreground">{phase === "queued" ? t("notStarted") : t("noStepInProgress")}</p>
        )}
      </div>
      <p className="sr-only" aria-live="polite">
        {t("live", { id: run.id, state: t(`state.${phase}`), done, total })}
      </p>
    </section>
  );
}
