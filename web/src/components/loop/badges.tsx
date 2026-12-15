"use client";

import { CalendarX } from "lucide-react";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";

import { Tag } from "@/components/data/identifier";
import { StatusPill, type StatusPillProps } from "@/components/status/status-badge";
import { decideHref, type ItemKind, type ItemState, type LoopItem, type ProjectGoal } from "@/lib/loop-queries";

import { GOAL_LOOKS, goalWord, KIND_ICONS, STATE_LOOKS, subjectOf } from "./model";

export function ItemStateBadge({ state, label, ...props }: StatusPillProps & { state: ItemState; label?: string }) {
  const t = useTranslations("loop.state");
  return <StatusPill look={STATE_LOOKS[state]} label={label ?? t(state)} data-status={state} data-testid="item-state" {...props} />;
}

export function KindTag({ kind }: { kind: ItemKind }) {
  const t = useTranslations("loop.kind");
  const Icon = KIND_ICONS[kind];
  return (
    <Tag data-kind={kind} data-testid="item-kind">
      <Icon aria-hidden="true" />
      {t(kind)}
    </Tag>
  );
}

export function KindIcon({ kind }: { kind: ItemKind }) {
  const Icon = KIND_ICONS[kind];
  return <Icon className="size-4 shrink-0 text-fg-subtle" aria-hidden="true" data-kind={kind} data-testid="item-kind-icon" />;
}

export function GoalStatusBadge({
  goal,
  overdueSince = null,
  ...props
}: StatusPillProps & { goal: Pick<ProjectGoal, "status" | "close_reason">; overdueSince?: string | null }) {
  const t = useTranslations("loop.goalStatus");
  if (goal.status === "active" && overdueSince) {
    return (
      <StatusPill
        look={{ tone: "attention", icon: CalendarX }}
        label={t("overdue", { date: overdueSince })}
        data-status="overdue"
        data-testid="goal-status"
        {...props}
      />
    );
  }
  const word = goalWord(goal);
  return <StatusPill look={GOAL_LOOKS[word]} label={t(word)} data-status={word} data-testid="goal-status" {...props} />;
}

export function GoalStatusCell({
  project,
  goal,
  overdueSince,
  asked,
  ...props
}: StatusPillProps & { project: string; goal: Pick<ProjectGoal, "status" | "close_reason">; overdueSince: string | null; asked: boolean }) {
  const t = useTranslations("loop.goalStatus");
  const late = goal.status === "active" && overdueSince !== null;
  return (
    <span className="inline-flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
      <GoalStatusBadge goal={goal} overdueSince={overdueSince} {...props} />
      {late && asked ? (
        <Link href={decideHref(project)} className="text-[13px] text-brand hover:text-brand-hover" data-testid="goal-overdue-link">
          {t("inbox")}
        </Link>
      ) : null}
    </span>
  );
}

export function useItemTitle(): (item: Pick<LoopItem, "kind" | "goal" | "claim" | "use_case" | "plan">) => string {
  const t = useTranslations("loop.title");
  const kind = useTranslations("loop.kind");
  return (item) => {
    const subject = subjectOf(item);
    return subject ? t(item.kind, { subject }) : kind(item.kind);
  };
}

function text(value: unknown): string {
  if (Array.isArray(value)) return value.join(", ");
  return value === undefined || value === null ? "" : String(value);
}

function count(value: unknown): number {
  return typeof value === "number" ? value : 0;
}

export function useWaitingText(): (item: Pick<LoopItem, "reason" | "waiting" | "failures" | "task">) => string | null {
  const t = useTranslations("loop.reason");
  const cycle = useTranslations("loop.cycle");
  const format = useFormatter();
  return (item) => {
    const figures = item.waiting;
    switch (item.reason) {
      case null:
        return null;
      case "concurrency":
        return figures.repos
          ? t("concurrencyRepos", { repos: text(figures.repos), max: count(figures.repo_max_running) })
          : t("concurrency", {
              running: count(figures.running),
              max: count(figures.max_running),
              cycle: figures.cycle === "business" || figures.cycle === "development" ? cycle(figures.cycle) : "",
            });
      case "rate":
        return t("rate", { dispatched: count(figures.dispatched), max: count(figures.dispatches_per_hour) });
      case "worker":
        return figures.worker ? t("worker", { worker: text(figures.worker), why: text(figures.why) }) : t("workerNone", { why: text(figures.why) });
      case "type_refused":
        return t("type_refused", { why: text(figures.why) });
      case "stable":
        return typeof figures.stable_at === "string"
          ? t("stable", { at: format.dateTime(new Date(figures.stable_at), { dateStyle: "medium", timeStyle: "short" }) })
          : t("stableSoon");
      case "split":
        return t("split", { task: text(figures.task ?? item.task ?? "?") });
      case "triage":
      case "loop_decision":
        return t(item.reason, { failures: count(figures.failures) || item.failures });
      case "srs_finding":
        return t("srs_finding", { findings: count(figures.findings) });
      case "merge_blocked":
        return t("merge_blocked", { merges: count(figures.merges) });
      case "merge_manual":
        return figures.by_hand && text(figures.by_hand) ? t("merge_manual", { repos: text(figures.by_hand) }) : t("merge_manualAny");
      case "plan_held":
        return t("plan_held", { steps: text(figures.steps) });
      case "acceptance_gap":
        return figures.criteria && text(figures.criteria)
          ? t("acceptance_gap", { criteria: text(figures.criteria) })
          : t("acceptance_gapQuestions", { questions: count(figures.questions) });
      default:
        return t(item.reason);
    }
  };
}
