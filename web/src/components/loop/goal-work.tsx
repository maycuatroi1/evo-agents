"use client";

import { ClipboardList, Lightbulb, ListChecks, TriangleAlert } from "lucide-react";
import type { Route } from "next";
import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { Identifier } from "@/components/data/identifier";
import { projectHref } from "@/components/shell/nav";
import { opportunitiesHref } from "@/lib/opportunity-links";
import { problemsHref } from "@/lib/problem-links";
import { taskHref } from "@/lib/core-plugin-links";
import type { WorkRef } from "@/lib/loop-queries";

type Kind = "problem" | "opportunity" | "plan" | "task";

const ICONS = { problem: TriangleAlert, opportunity: Lightbulb, plan: ClipboardList, task: ListChecks };

function hrefOf(project: string, kind: Kind, code: string): Route {
  if (kind === "problem") return problemsHref(project, code);
  if (kind === "opportunity") return opportunitiesHref(project, code);
  if (kind === "plan") return projectHref(project, `plans/${encodeURIComponent(code)}`);
  return taskHref(project, code);
}

function Row({ project, kind, work }: { project: string; kind: Kind; work: WorkRef }) {
  const t = useTranslations("loop.goal.work");
  const Icon = ICONS[kind];
  const key = `${kind}.${work.status}`;
  return (
    <li className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2" data-testid="goal-work-row" data-kind={kind} data-code={work.code}>
      <Icon className="size-4 shrink-0 text-muted-foreground" aria-label={t(`kinds.${kind}`)} role="img" />
      <Identifier value={kind === "task" ? `#${work.code}` : work.code} href={hrefOf(project, kind, work.code)} />
      <span className="min-w-0 flex-1 truncate text-[13px]" title={work.title}>
        {work.title}
      </span>
      <span className="shrink-0 text-xs text-muted-foreground" data-testid="goal-work-status">
        {t.has(key as never) ? t(key as never) : work.status}
      </span>
    </li>
  );
}

export function GoalWorkCard({
  project,
  problem,
  opportunity,
  plans,
  tasks,
  plansLink,
}: {
  project: string;
  problem: WorkRef | null;
  opportunity: WorkRef | null;
  plans: WorkRef[];
  tasks: WorkRef[];
  plansLink: ReactNode;
}) {
  const t = useTranslations("loop.goal.work");
  const rows = [
    ...(problem ? [{ kind: "problem" as const, work: problem }] : []),
    ...(opportunity ? [{ kind: "opportunity" as const, work: opportunity }] : []),
    ...plans.map((work) => ({ kind: "plan" as const, work })),
    ...tasks.map((work) => ({ kind: "task" as const, work })),
  ];
  return (
    <section aria-labelledby="goal-work-title" className="min-w-0 rounded-md border bg-card shadow-raised" data-testid="goal-work">
      <div className="flex min-h-12 items-center gap-2 border-b px-4 py-2">
        <h2 id="goal-work-title" className="text-[15px] leading-[22px] font-semibold">
          {t("title")}
        </h2>
        <span className="ml-auto text-[13px]">{plansLink}</span>
      </div>
      {rows.length === 0 ? (
        <p className="px-4 py-4 text-[13px] text-muted-foreground" data-testid="goal-work-empty">
          {t("none")}
        </p>
      ) : (
        <ul className="divide-y">
          {rows.map(({ kind, work }) => (
            <Row key={`${kind}:${work.code}`} project={project} kind={kind} work={work} />
          ))}
        </ul>
      )}
    </section>
  );
}
