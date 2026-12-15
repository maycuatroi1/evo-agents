"use client";

import { Goal, RadioTower, Signpost } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { type ReactNode, useMemo } from "react";

import { CellMain, DataTable, dataTableColumns } from "@/components/data/data-table";
import { Identifier, NAME_LINK } from "@/components/data/identifier";
import { TabNav, type TabLink } from "@/components/data/tab-nav";
import { PageHeader } from "@/components/shell/page-header";
import { QueryView, useHubQuery } from "@/components/states/query-view";
import { EmptyState, TableSkeleton } from "@/components/states/states";
import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";
import { decideHref, goalsHref, goalsQuery, goalWorkHref, LOOP_REFRESH_MS, type LoopGoal, loopGoalsQuery, type ProjectGoal } from "@/lib/loop-queries";
import { signalsHref } from "@/lib/signal-queries";
import { cn } from "@/lib/utils";

import { GoalStatusCell } from "./badges";
import { useLoopViewer } from "./hooks";
import { GoalProgress, OpenItems, ReachedBadge, useMetricText } from "./goal-parts";

type Row = { goal: ProjectGoal; figure: LoopGoal | null };

const NARROW_HIDDEN = { progress: "hidden sm:table-cell", items: "hidden lg:table-cell", deadline: "hidden xl:table-cell", owner: "hidden md:table-cell" };

function GoalsTable({ project, rows }: { project: string; rows: Row[] }) {
  const t = useTranslations("loop.goals");
  const asked = useLoopViewer(project)?.admin ?? false;
  const metricText = useMetricText();
  const columns = useMemo(() => {
    const helper = dataTableColumns<Row>();
    return helper.columns([
      helper.accessor((row) => row.goal.code, {
        id: "goal",
        header: () => t("columns.goal"),
        meta: { primary: true },
        enableSorting: false,
        cell: (info) => {
          const { goal } = info.row.original;
          const metric = goal.metric ? metricText(goal.metric) : t("noMetric");
          const scope = goal.srs_document ? t("srsScope", { scope: goal.srs_heading ? `${goal.srs_document} / ${goal.srs_heading}` : goal.srs_document }) : null;
          const sub = scope ? `${metric}, ${scope}` : metric;
          return (
            <CellMain sub={sub} subTitle={sub}>
              <Identifier value={goal.code} />
              <Link href={goalsHref(project, goal.code)} className={cn(NAME_LINK, "truncate")} title={goal.statement} data-testid="goal-link" data-goal={goal.code}>
                {goal.statement}
              </Link>
            </CellMain>
          );
        },
      }),
      helper.display({
        id: "progress",
        header: () => t("columns.now"),
        cell: (info) => {
          const { goal, figure } = info.row.original;
          return (
            <div className="flex min-w-0 items-center gap-3">
              <GoalProgress metric={goal.metric} figure={figure} />
              {goal.metric && goal.status !== "closed" ? <ReachedBadge figure={figure} /> : null}
            </div>
          );
        },
      }),
      helper.accessor((row) => row.goal.status, {
        id: "status",
        header: () => t("columns.status"),
        enableSorting: false,
        cell: (info) => (
          <GoalStatusCell project={project} goal={info.row.original.goal} overdueSince={info.row.original.figure?.overdue_since ?? null} asked={asked} />
        ),
      }),
      helper.display({
        id: "items",
        header: () => t("columns.items"),
        cell: (info) => <OpenItems items={info.row.original.figure?.items ?? null} doneHref={goalWorkHref(project, info.row.original.goal.code)} />,
      }),
      helper.accessor((row) => row.goal.deadline ?? "", {
        id: "deadline",
        header: () => t("columns.deadline"),
        enableSorting: false,
        cell: (info) => <span className="whitespace-nowrap tabular-nums">{info.row.original.goal.deadline ?? "-"}</span>,
      }),
      helper.accessor((row) => row.goal.owner, {
        id: "owner",
        header: () => t("columns.owner"),
        enableSorting: false,
        cell: (info) => <span className="whitespace-nowrap">{info.getValue()}</span>,
      }),
    ]);
  }, [t, project, metricText, asked]);
  return (
    <DataTable
      data={rows}
      columns={columns}
      caption={t("caption", { project })}
      getRowId={(row) => row.goal.code}
      columnClassNames={NARROW_HIDDEN}
      testId="goals-table"
      mobile={({ goal, figure }) => ({
        title: goal.statement,
        titleText: goal.statement,
        href: goalsHref(project, goal.code),
        tags: <Identifier value={goal.code} />,
        status: <GoalStatusCell project={project} goal={goal} overdueSince={figure?.overdue_since ?? null} asked={asked} />,
        meta: goal.metric ? [metricText(goal.metric), figure?.value != null ? t("now", { value: figure.value }) : t("noSignal")].join(", ") : t("noMetric"),
        data: { goal: goal.code },
      })}
    />
  );
}

function GoalsList({ project, initialError }: { project: string; initialError: ApiErrorInfo | null }) {
  const t = useTranslations("loop.goals");
  const state = useHubQuery(goalsQuery(browserApi, project), initialError);
  const figures = useHubQuery({ ...loopGoalsQuery(browserApi, project), refetchInterval: LOOP_REFRESH_MS });
  const byCode = new Map((figures.status === "success" ? figures.data : []).map((figure) => [figure.code, figure]));
  return (
    <QueryView state={state} loading={<TableSkeleton rows={3} />}>
      {(goals) =>
        goals.length === 0 ? (
          <EmptyState icon={Goal} title={t("emptyTitle")} description={t("emptyText")} testId="goals-empty" />
        ) : (
          <GoalsTable project={project} rows={goals.map((goal) => ({ goal, figure: byCode.get(goal.code) ?? null }))} />
        )
      }
    </QueryView>
  );
}

export function GoalsPage({
  project,
  tab = "goals",
  initialError = null,
  children,
}: {
  project: string;
  tab?: "goals" | "signals";
  initialError?: ApiErrorInfo | null;
  children?: ReactNode;
}) {
  const t = useTranslations("loop.goals");
  const tabs: TabLink[] = [
    { id: "goals", label: t("tabs.goals"), href: goalsHref(project), icon: Goal },
    { id: "signals", label: t("tabs.signals"), href: signalsHref(project), icon: RadioTower },
  ];
  return (
    <div className="flex min-w-0 flex-col gap-6" data-testid="goals-page">
      <PageHeader
        title={t("title")}
        actions={
          <Button asChild variant="secondary">
            <Link href={decideHref(project)} data-testid="goals-decide">
              <Signpost aria-hidden="true" />
              {t("decide")}
            </Link>
          </Button>
        }
      />
      <TabNav label={t("tabs.label")} tabs={tabs} current={tab} testId="goals-tabs" tabTestId="goals-tab" />
      {tab === "signals" ? children : <GoalsList project={project} initialError={initialError} />}
    </div>
  );
}
