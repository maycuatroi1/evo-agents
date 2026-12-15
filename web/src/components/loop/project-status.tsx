"use client";

import { useQuery } from "@tanstack/react-query";
import type { Route } from "next";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { NAME_LINK } from "@/components/data/identifier";
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { browserApi } from "@/lib/api/browser";
import { call } from "@/lib/api/client";
import {
  goalsHref,
  goalsQuery,
  itemHref,
  LOOP_REFRESH_MS,
  type LoopItem,
  loopGoalsQuery,
  loopItemsQuery,
} from "@/lib/loop-queries";
import { overviewQuery } from "@/lib/queries";
import { cn } from "@/lib/utils";

import { GoalStatusCell, ItemStateBadge, useItemTitle, useWaitingText } from "./badges";
import { GoalProgress } from "./goal-parts";
import { useLoopViewer } from "./hooks";

const OPEN_ITEMS = { state: null, kind: null, goal: null, open: true } as const;
const FAILURE_DAYS = 7;
const SECTION_REFRESH_MS = LOOP_REFRESH_MS;

export function isRunning(item: Pick<LoopItem, "state">): boolean {
  return item.state === "running";
}

export function isBlocked(item: Pick<LoopItem, "state" | "reason">): boolean {
  return item.state === "waiting_human" || (item.state === "queued" && item.reason !== null);
}

function useProjectItems(project: string) {
  return useQuery({ ...loopItemsQuery(browserApi, project, OPEN_ITEMS), refetchInterval: SECTION_REFRESH_MS });
}

function useProjectAsks(project: string) {
  const query = useQuery({ ...overviewQuery(browserApi), refetchInterval: SECTION_REFRESH_MS });
  const asks = query.data?.open_decisions.filter((decision) => decision.project === project && decision.asks_you);
  return { ...query, asks };
}

function useFailures(project: string) {
  return useQuery({
    queryKey: ["projects", project, "status", "failures", FAILURE_DAYS],
    queryFn: ({ signal }) =>
      call(browserApi().GET("/v1/projects/{project}/runs/stats", { params: { path: { project }, query: { days: FAILURE_DAYS } }, signal })),
    refetchInterval: SECTION_REFRESH_MS,
  });
}

function Figure({ label, value, sub, href, testId }: { label: string; value: number | null; sub?: ReactNode; href: Route; testId: string }) {
  const t = useTranslations("projectStatus");
  return (
    <div className="flex min-w-0 flex-col gap-0.5 bg-card px-4 py-3" data-testid={testId}>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="flex flex-wrap items-baseline gap-x-2">
        <Link href={href} className={cn(NAME_LINK, "text-2xl leading-8 font-semibold tabular-nums")} aria-label={t("open", { label })}>
          {value ?? "-"}
        </Link>
        {sub ? <span className="text-xs text-muted-foreground">{sub}</span> : null}
      </dd>
    </div>
  );
}

function Numbers({ project }: { project: string }) {
  const t = useTranslations("projectStatus.figures");
  const items = useProjectItems(project);
  const { asks } = useProjectAsks(project);
  const failures = useFailures(project);
  const base = `/p/${encodeURIComponent(project)}`;
  const failed = failures.data ? failures.data.total.failed + failures.data.total.lost : null;
  const ended = failures.data ? failures.data.total.done + failures.data.total.failed + failures.data.total.lost : null;
  return (
    <dl
      className="grid grid-cols-2 gap-px overflow-hidden rounded-md border bg-border shadow-raised lg:grid-cols-4"
      data-testid="project-figures"
    >
      <Figure
        label={t("running")}
        value={items.data ? items.data.items.filter(isRunning).length : null}
        href={`${base}/loop/items?state=running` as Route}
        testId="figure-running"
      />
      <Figure
        label={t("blocked")}
        value={items.data ? items.data.items.filter(isBlocked).length : null}
        href={`${base}/loop` as Route}
        testId="figure-blocked"
      />
      <Figure label={t("needsYou")} value={asks ? asks.length : null} href={`/inbox?project=${encodeURIComponent(project)}` as Route} testId="figure-needs-you" />
      <Figure
        label={t("failed", { days: FAILURE_DAYS })}
        value={failed}
        sub={ended === null || failed === 0 ? null : t("failedOf", { ended })}
        href={`${base}/insights?days=${FAILURE_DAYS}` as Route}
        testId="figure-failed"
      />
    </dl>
  );
}

function Section({ title, count, testId, children }: { title: string; count?: number; testId: string; children: ReactNode }) {
  return (
    <section className="flex min-w-0 flex-col gap-2" data-testid={testId}>
      <h2 className="text-sm font-semibold">
        {title}
        {count === undefined ? null : <span className="ml-2 font-normal text-muted-foreground tabular-nums">{count}</span>}
      </h2>
      <div className="overflow-hidden rounded-md border bg-card shadow-raised">{children}</div>
    </section>
  );
}

function Rows({ caption, headers, rows }: { caption: string; headers: string[]; rows: { key: string | number; cells: ReactNode[] }[] }) {
  return (
    <Table scrollLabel={caption}>
      <TableCaption className="sr-only">{caption}</TableCaption>
      <TableHeader className="bg-muted/50">
        <TableRow className="hover:bg-transparent">
          {headers.map((header) => (
            <TableHead key={header} className="h-9 px-3 text-xs text-muted-foreground">
              {header}
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row) => (
          <TableRow key={row.key}>
            {row.cells.map((cell, column) => (
              <TableCell key={column} className="px-3 py-2 align-top whitespace-normal">
                {cell}
              </TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function Goals({ project }: { project: string }) {
  const t = useTranslations("projectStatus.goals");
  const goals = useQuery({ ...goalsQuery(browserApi, project), refetchInterval: SECTION_REFRESH_MS });
  const figures = useQuery({ ...loopGoalsQuery(browserApi, project), refetchInterval: SECTION_REFRESH_MS });
  const asked = useLoopViewer(project)?.admin ?? false;
  const active = (goals.data ?? []).filter((goal) => goal.status !== "closed");
  if (goals.isPending) return null;
  const byCode = new Map((figures.data ?? []).map((figure) => [figure.code, figure]));
  if (active.length === 0) {
    return (
      <Section title={t("title")} testId="status-goals">
        <p className="px-3 py-3 text-sm text-muted-foreground" data-testid="status-goals-empty">
          {t("empty")}
        </p>
      </Section>
    );
  }
  return (
    <Section title={t("title")} count={active.length} testId="status-goals">
      <Rows
        caption={t("title")}
        headers={[t("goal"), t("progress"), t("status")]}
        rows={active.map((goal) => ({
          key: goal.code,
          cells: [
            <Link key="goal" href={goalsHref(project, goal.code)} className={NAME_LINK} data-testid="status-goal-link">
              {goal.statement}
            </Link>,
            <GoalProgress key="progress" metric={goal.metric} figure={byCode.get(goal.code) ?? null} />,
            <GoalStatusCell key="status" project={project} goal={goal} overdueSince={byCode.get(goal.code)?.overdue_since ?? null} asked={asked} />,
          ],
        }))}
      />
    </Section>
  );
}

function Work({ project }: { project: string }) {
  const t = useTranslations("projectStatus.work");
  const title = useItemTitle();
  const waiting = useWaitingText();
  const items = useProjectItems(project);
  const running = (items.data?.items ?? []).filter(isRunning);
  const blocked = (items.data?.items ?? []).filter(isBlocked);
  const link = (item: LoopItem) => (
    <Link key="item" href={itemHref(project, item.id)} className={NAME_LINK} data-testid="status-item-link">
      {title(item)}
    </Link>
  );
  return (
    <>
      {running.length > 0 ? (
        <Section title={t("running")} count={running.length} testId="status-running">
          <Rows
            caption={t("running")}
            headers={[t("item"), t("goal")]}
            rows={running.map((item) => ({ key: item.id, cells: [link(item), item.goal ?? "-"] }))}
          />
        </Section>
      ) : null}
      {blocked.length > 0 ? (
        <Section title={t("blocked")} count={blocked.length} testId="status-blocked">
          <Rows
            caption={t("blocked")}
            headers={[t("item"), t("state"), t("waitingFor")]}
            rows={blocked.map((item) => ({
              key: item.id,
              cells: [link(item), <ItemStateBadge key="state" state={item.state} />, waiting(item) ?? "-"],
            }))}
          />
        </Section>
      ) : null}
    </>
  );
}

function Asks({ project }: { project: string }) {
  const t = useTranslations("projectStatus.asks");
  const format = useFormatter();
  const { asks } = useProjectAsks(project);
  if (!asks || asks.length === 0) return null;
  return (
    <Section title={t("title")} count={asks.length} testId="status-asks">
      <Rows
        caption={t("title")}
        headers={[t("question"), t("source"), t("asked")]}
        rows={asks.map((decision) => ({
          key: decision.id,
          cells: [
            <Link key="question" href={`/inbox?decision=${decision.id}` as Route} className={NAME_LINK} data-testid="status-ask-link">
              {decision.question}
            </Link>,
            decision.plan_title ?? `#${decision.run_id}`,
            <time key="asked" dateTime={decision.asked_at} className="whitespace-nowrap tabular-nums">
              {format.relativeTime(new Date(decision.asked_at))}
            </time>,
          ],
        }))}
      />
    </Section>
  );
}

export function ProjectStatus({ project }: { project: string }) {
  return (
    <div className="flex min-w-0 flex-col gap-6" data-testid="project-status">
      <Numbers project={project} />
      <Asks project={project} />
      <Goals project={project} />
      <Work project={project} />
    </div>
  );
}
