"use client";

import { Ban, Check } from "lucide-react";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";
import { memo, type MouseEvent, type ReactNode } from "react";

import { ProblemChips } from "@/components/data/problem-chips";
import { calendarDay, changeKind, currentPosition, planFinished, planName } from "@/lib/plan-list";
import type { PlanSummary } from "@/lib/plans";
import { cn } from "@/lib/utils";

import { planHref } from "./links";
import { StepStrip } from "./progress";

function LastChange({ at, today, timeZone }: { at: string; today: string | null; timeZone: string }) {
  const t = useTranslations("plans.list");
  const format = useFormatter();
  const date = new Date(at);
  const full = format.dateTime(date, { dateStyle: "medium", timeStyle: "short" });
  let text: string;
  // On the server and during hydration the day is not known yet: the date, which reads the same everywhere.
  if (today === null) text = format.dateTime(date, { dateStyle: "medium" });
  else {
    const kind = changeKind(calendarDay(date, timeZone), today);
    if (kind === "time") text = format.dateTime(date, { timeStyle: "short" });
    else if (kind === "yesterday") text = t("yesterday");
    else if (kind === "weekday") text = format.dateTime(date, { weekday: "long" });
    else if (kind === "date") text = format.dateTime(date, { day: "numeric", month: "short" });
    else text = format.dateTime(date, { dateStyle: "medium" });
  }
  return (
    <time dateTime={at} title={full} className="whitespace-nowrap tabular-nums" data-testid="plan-changed">
      {text}
    </time>
  );
}

function CurrentStep({ plan }: { plan: PlanSummary }) {
  const t = useTranslations("plans.list");
  const step = plan.current_step ?? null;
  const base = "min-w-0 truncate text-[13px] leading-[18px]";
  if (!step) {
    return (
      <span className={cn(base, "text-muted-foreground")} data-testid="plan-current-step" data-status="none">
        {plan.steps_total > 0 ? t("allDone", { total: plan.steps_total }) : t("noSteps")}
      </span>
    );
  }
  const position = currentPosition(plan);
  const values = { total: plan.steps_total, title: step.title ?? step.key };
  const text = position === null ? t("currentStepKey", { key: step.key, ...values }) : t("currentStep", { position, ...values });
  const blocked = step.status === "blocked";
  return (
    <span
      className={cn(base, "flex items-center gap-1", blocked ? "font-medium text-danger" : "text-muted-foreground")}
      title={text}
      data-testid="plan-current-step"
      data-status={step.status ?? "pending"}
      data-step={step.key}
    >
      {blocked ? <Ban className="size-3.5 shrink-0" aria-hidden="true" /> : null}
      <span className="min-w-0 truncate">
        {blocked ? <span className="sr-only">{t("blocked")} </span> : null}
        {text}
      </span>
    </span>
  );
}

export const PlanRow = memo(function PlanRow({
  project,
  plan,
  activity,
  today,
  timeZone,
  selected,
  onSelect,
  onPeek,
  peeked,
}: {
  project: string;
  plan: PlanSummary;
  activity: ReactNode;
  today: string | null;
  timeZone: string;
  selected: boolean;
  onSelect: (planId: string, selected: boolean) => void;
  onPeek: ((planId: string) => void) | null;
  peeked: boolean;
}) {
  const t = useTranslations("plans");
  const name = planName(plan);
  const finished = planFinished(plan);
  const peek = (event: MouseEvent<HTMLAnchorElement>) => {
    if (!onPeek || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    onPeek(plan.plan_id);
  };
  return (
    <li
      className={cn(
        "relative grid min-h-14 gap-x-6 gap-y-2 px-4 py-3 transition-colors hover:bg-accent",
        "md:grid-cols-[minmax(0,1fr)_minmax(8rem,13rem)_minmax(0,15rem)] md:items-center",
        "[&_:is(a,button):not([data-row-link])]:relative [&_:is(a,button):not([data-row-link])]:z-[1]",
        finished && "text-muted-foreground",
        (selected || peeked) && "bg-surface-selected",
      )}
      data-testid="plan-row"
      data-plan-id={plan.plan_id}
      data-finished={finished}
      data-selected={selected}
      aria-current={peeked || undefined}
    >
      <div className="flex min-w-0 flex-col gap-0.5">
        <div className="flex min-w-0 items-center gap-2">
          <span className="relative z-[1] -my-1 -ml-1 inline-flex size-6 shrink-0 items-center justify-center">
            <input
              type="checkbox"
              checked={selected}
              onChange={(event) => onSelect(plan.plan_id, event.target.checked)}
              aria-label={t("list.select", { plan: name })}
              className="peer absolute inset-0 m-0 size-6 cursor-pointer opacity-0"
              data-testid="plan-select"
            />
            <span
              aria-hidden="true"
              className={cn(
                "pointer-events-none flex size-4 items-center justify-center rounded-xs border transition-colors",
                "peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-ring",
                selected ? "border-primary bg-primary text-primary-foreground" : "border-control bg-card",
              )}
            >
              {selected ? <Check className="size-3" strokeWidth={3} /> : null}
            </span>
          </span>
          <Link
            href={planHref(project, plan.plan_id)}
            onClick={peek}
            title={name}
            data-row-link=""
            data-testid="plan-link"
            className={cn(
              "min-w-0 truncate text-sm leading-5 font-medium transition-colors hover:text-brand",
              finished ? "text-muted-foreground" : "text-foreground",
              "after:absolute after:inset-0 after:content-[''] focus-visible:outline-none",
              "focus-visible:after:rounded-xs focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-ring",
            )}
          >
            {name}
          </Link>
          {activity}
        </div>
        {name !== plan.plan_id ? (
          <span className="min-w-0 truncate font-mono text-xs leading-4 text-fg-subtle" data-testid="plan-slug">
            {plan.plan_id}
          </span>
        ) : null}
        <CurrentStep plan={plan} />
      </div>
      <div className="flex min-w-0 items-center gap-2">
        <StepStrip steps={plan.steps ?? []} className="flex-1" />
        <span className="shrink-0 text-xs leading-4 tabular-nums" data-testid="plan-steps-count">
          <span aria-hidden="true">{t("list.stepsCount", { done: plan.steps_done, total: plan.steps_total })}</span>
          <span className="sr-only">{t("progress.doneOfTotal", { done: plan.steps_done, total: plan.steps_total })}</span>
        </span>
      </div>
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-xs leading-4 text-muted-foreground md:justify-end">
        <span className="min-w-0 truncate font-mono" title={plan.updated_by} data-testid="plan-owner">
          <span className="sr-only">{t("list.changedBy")} </span>
          {plan.updated_by}
        </span>
        <LastChange at={plan.updated_at} today={today} timeZone={timeZone} />
        <ProblemChips project={project} codes={plan.problems ?? []} className="md:order-first" />
      </div>
    </li>
  );
});
