"use client";

import type { Route } from "next";
import { useTranslations } from "next-intl";
import Link from "next/link";
import { type ReactNode, useMemo } from "react";

import { DataCard } from "@/components/data/data-card";
import type { DataListRow } from "@/components/data/data-list";
import { CellMain, DataTable, dataTableColumns } from "@/components/data/data-table";
import { RunRef, Tag } from "@/components/data/identifier";
import { CARD_LINK, HomeCard } from "@/components/home/parts";
import { runHref } from "@/components/runs/queries";
import { QueryView, useHubQuery } from "@/components/states/query-view";
import { ListSkeleton, TableSkeleton } from "@/components/states/states";
import { StatusBadge } from "@/components/status/status-badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Ago } from "@/components/workers/ago";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";

import { useLensText } from "./badges";
import { CuratorHeader, CuratorTabs } from "./curator-header";
import { useCuratorViewer } from "./hooks";
import { nightOutcome, periodBudget, shiftHours } from "./model";
import { proposalsHref, NightStrip, NoCharter } from "./night-strip";
import { Fact, Facts, useDay, useMoney, useShiftText } from "./parts";
import { EvolveCard } from "./evolve-card";
import { ProbeReport } from "./probe-lazy";
import { type CuratorStatus, curatorHref, curatorStatusQuery, type NightList, type NightSummary, nightsQuery } from "./queries";

export function CuratorHeadSkeleton() {
  return (
    <div className="flex flex-col gap-4">
      <Skeleton className="h-7 w-40" />
      <Skeleton className="h-11 w-full max-w-sm" />
    </div>
  );
}

export function CuratorSkeleton({ children }: { children?: ReactNode }) {
  return children ?? <ListSkeleton metrics={4} rows={5} />;
}
function briefsHref(project: string): Route {
  return `/inbox?kind=notice&project=${encodeURIComponent(project)}` as Route;
}

function ScheduleCard({ project, status }: { project: string; status: CuratorStatus }) {
  const t = useTranslations("curator.schedule");
  const tPeriod = useTranslations("curator.periods");
  const shift = useShiftText();
  const viewer = useCuratorViewer(project);
  const money = useMoney();
  const day = useDay();
  const charter = status.charter;
  if (!charter) return null;
  const schedule = status.schedules[0] ?? null;
  const night = status.night;
  return (
    <HomeCard
      title={t("title")}
      testId="curator-schedule"
      action={
        <Link href={curatorHref(project, "charter")} className={CARD_LINK}>
          {t("charter", { revision: charter.revision })}
        </Link>
      }
    >
      <Facts>
        <Fact label={t("window")}>
          {shift.hours(shiftHours(charter))}
        </Fact>
        {night ? (
          <Fact label={t("now")} testId="curator-local-time">
            <span className="tabular-nums">{night.local_time}</span>, {night.in_window ? t("inWindow") : t("outWindow")}
          </Fact>
        ) : null}
        <Fact label={t("owner")}>
          <span className="font-mono text-xs">{charter.schedule_owner}</span>
        </Fact>
        <Fact label={charter.pacing ? t("capsPaced", { period: tPeriod(charter.pacing.period) }) : t("caps")}>
          {t("capsValue", { budget: money(periodBudget(charter)), runs: charter.max_runs_per_night ?? 0 })}
        </Fact>
        <Fact label={t("brief")}>{t("briefValue", { at: charter.brief_at ?? "07:00" })}</Fact>
        {status.last_brief ? (
          <Fact label={t("lastBrief")} testId="curator-last-brief">
            <span className="inline-flex flex-wrap items-center gap-x-2">
              <span>
                {t("lastBriefValue", { night: day(status.last_brief.night), to: status.last_brief.to })}, <Ago value={status.last_brief.sent_at} never="" />
              </span>
              {viewer !== null && viewer.login === status.last_brief.to ? (
                <Link href={briefsHref(project)} className={CARD_LINK} data-testid="curator-last-brief-link">
                  {t("readBrief")}
                </Link>
              ) : null}
            </span>
          </Fact>
        ) : null}
        {schedule?.paused_at ? (
          <Fact label={t("paused")} testId="curator-paused-fact">
            {schedule.paused_by === null ? t("pausedByHub") : t("pausedBy", { login: schedule.paused_by })}{" "}
            <Ago value={schedule.paused_at} never="" />
          </Fact>
        ) : null}
        {schedule?.pause_reason ? (
          <Fact label={t("pauseReason")} testId="curator-pause-reason">
            <span className="text-pretty">{schedule.pause_reason}</span>
          </Fact>
        ) : null}
      </Facts>
    </HomeCard>
  );
}

function LastReviewCard({ project, status }: { project: string; status: CuratorStatus }) {
  const t = useTranslations("curator.lastReview");
  const lens = useLensText();
  const day = useDay();
  const last = status.last_review_run;
  return (
    <HomeCard
      title={t("title")}
      testId="curator-last-review"
      action={
        last ? (
          <Link href={proposalsHref(project, { run: last.id })} className={CARD_LINK} data-testid="curator-last-review-proposals">
            {t("proposalsLink", { count: last.proposals })}
          </Link>
        ) : null
      }
    >
      {last ? (
        <Facts>
          <Fact label={t("run")}>
            <span className="inline-flex flex-wrap items-center gap-2">
              <RunRef id={last.id} href={runHref(project, last.id)} label={t("openRun", { id: last.id })} data-testid="curator-last-review-run" />
              <StatusBadge kind="run" status={last.state} />
            </span>
          </Fact>
          <Fact label={t("night")}>{day(last.night)}</Fact>
          <Fact label={t("lenses")}>
            <span className="flex flex-wrap gap-1.5">
              {last.lenses.length > 0 ? last.lenses.map((name) => <Tag key={name}>{lens(name)}</Tag>) : <span className="text-muted-foreground">-</span>}
            </span>
          </Fact>
          <Fact label={t("wrote")}>{t("wroteValue", { findings: last.findings, proposals: last.proposals })}</Fact>
          <Fact label={t("ended")}>
            {last.finished_at ? <Ago value={last.finished_at} never="-" /> : <span className="text-muted-foreground">{t("notEnded")}</span>}
          </Fact>
        </Facts>
      ) : (
        <p className="px-4 py-6 text-[13px] text-muted-foreground" data-testid="curator-last-review-none">
          {t("none")}
        </p>
      )}
    </HomeCard>
  );
}

function NightMeta({ night }: { night: NightSummary }) {
  const t = useTranslations("curator.nights");
  const outcome = nightOutcome(night);
  return t(`outcome.${outcome}`, { done: night.done, failed: night.failed, active: night.active, runs: night.runs });
}

function NightsTable({ project, list }: { project: string; list: NightList }) {
  const t = useTranslations("curator.nights");
  const money = useMoney();
  const day = useDay();
  const caption = t("caption", { project });
  const columns = useMemo(() => {
    const helper = dataTableColumns<NightSummary>();
    return helper.columns([
      helper.display({
        id: "night",
        header: () => t("columns.night"),
        meta: { primary: true },
        cell: (info) => {
          const night = info.row.original;
          return (
            <CellMain sub={<NightMeta night={night} />} danger={nightOutcome(night) === "failed"}>
              <span className="truncate" data-testid="curator-night-date">
                {day(night.night, "long")}
              </span>
              {night.active > 0 ? <StatusBadge kind="curator" status="running" data-testid="curator-night-state" /> : null}
            </CellMain>
          );
        },
      }),
      helper.display({
        id: "runs",
        header: () => t("columns.runs"),
        meta: { numeric: true },
        cell: (info) => <span className="tabular-nums">{info.row.original.runs}</span>,
      }),
      helper.display({
        id: "cost",
        header: () => t("columns.cost"),
        meta: { numeric: true },
        cell: (info) => (
          <span className="tabular-nums" title={list.budget_usd !== null ? t("costOf", { budget: money(list.budget_usd) }) : undefined}>
            {money(info.row.original.cost_usd)}
          </span>
        ),
      }),
      helper.display({
        id: "review",
        header: () => t("columns.review"),
        cell: (info) => {
          const review = info.row.original.review_run;
          if (!review) return <span className="text-fg-subtle">{t("noReview")}</span>;
          return (
            <span className="inline-flex items-center gap-2 whitespace-nowrap">
              <RunRef id={review.id} href={runHref(project, review.id)} label={t("openRun", { id: review.id })} />
              <StatusBadge kind="run" status={review.state} />
            </span>
          );
        },
      }),
      helper.display({
        id: "proposals",
        header: () => t("columns.proposals"),
        meta: { numeric: true },
        cell: (info) => {
          const review = info.row.original.review_run;
          if (!review) return <span className="text-fg-subtle">-</span>;
          return (
            <Link
              href={proposalsHref(project, { run: review.id })}
              className="font-medium text-brand tabular-nums underline-offset-4 hover:underline"
              aria-label={t("proposalsOf", { count: review.proposals, id: review.id })}
              data-testid="curator-night-proposals"
            >
              {review.proposals}
            </Link>
          );
        },
      }),
    ]);
  }, [t, day, money, project, list.budget_usd]);

  const mobile = (night: NightSummary): DataListRow => {
    const review = night.review_run;
    const detail = t("mobileMeta", { runs: night.runs, cost: money(night.cost_usd), proposals: review?.proposals ?? 0 });
    return {
      title: day(night.night, "long"),
      href: review ? proposalsHref(project, { run: review.id }) : undefined,
      status: review ? <StatusBadge kind="run" status={review.state} /> : undefined,
      meta: detail,
      metaText: detail,
      danger: nightOutcome(night) === "failed",
      data: { night: night.night },
    };
  };

  return (
    <DataTable
      data={list.nights}
      columns={columns}
      caption={caption}
      getRowId={(row) => row.night}
      columnClassNames={{ cost: "hidden sm:table-cell", review: "hidden md:table-cell" }}
      testId="curator-nights"
      mobile={mobile}
    />
  );
}

function Nights({ project, status }: { project: string; status: CuratorStatus }) {
  const t = useTranslations("curator.nights");
  const shift = useShiftText();
  const nights = useHubQuery(nightsQuery(browserApi, project));
  const charter = status.charter;
  return (
    <section aria-labelledby="curator-nights-title" className="flex flex-col gap-3">
      <h2 id="curator-nights-title" className="text-[15px] leading-[22px] font-semibold">
        {t("title")}
      </h2>
      <DataCard>
        <QueryView state={nights} loading={<TableSkeleton rows={4} />}>
          {(list) =>
            list.nights.length === 0 ? (
              <p className="px-4 py-6 text-[13px] text-muted-foreground" data-testid="curator-nights-empty">
                {charter ? shift.empty(shiftHours(charter)) : t("emptyNoCharter")}
              </p>
            ) : (
              <NightsTable project={project} list={list} />
            )
          }
        </QueryView>
      </DataCard>
    </section>
  );
}

export function CuratorPage({ project, initialError }: { project: string; initialError: ApiErrorInfo | null }) {
  const status = useHubQuery(curatorStatusQuery(browserApi, project), initialError, { live: true });
  return (
    <QueryView state={status} loading={<CuratorSkeleton />}>
      {(found) => (
        <div className="flex flex-col gap-6" data-testid="curator-page" data-state={found.state ?? "off"}>
          <CuratorHeader project={project} status={found} />
          <CuratorTabs project={project} waiting={found.open_proposals} />
          {found.charter === null ? (
            <NoCharter project={project} />
          ) : (
            <>
              <NightStrip project={project} status={found} />
              <div className="grid items-start gap-4 lg:grid-cols-2">
                <ScheduleCard project={project} status={found} />
                <LastReviewCard project={project} status={found} />
              </div>
              <ProbeReport project={project} />
              <EvolveCard project={project} />
              <Nights project={project} status={found} />
            </>
          )}
        </div>
      )}
    </QueryView>
  );
}

export function useCuratorStatus(project: string, initialError: ApiErrorInfo | null = null) {
  return useHubQuery(curatorStatusQuery(browserApi, project), initialError);
}
