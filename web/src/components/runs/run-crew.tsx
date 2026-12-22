"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useEffect, useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { isApiError } from "@/lib/api/errors";

import { Ago } from "@/components/data/ago";
import { STATUS_LOOKS, type RunStatus, StatusPill, TONE_TEXT } from "@/components/status/status-badge";
import { buttonVariants } from "@/components/ui/button";
import { browserApi } from "@/lib/api/browser";
import { call } from "@/lib/api/client";
import { chatHref } from "@/lib/chat-keys";
import { chatRunHref } from "@/lib/chats";
import { cn } from "@/lib/utils";

import { CircleAlert, CircleCheck, RotateCw, WifiOff } from "lucide-react";

import { type CrewAsked, type CrewRun, crewOrder, hasCrew } from "./crew-model";
import { type Run } from "./queries";

const CREW_FRESH_MS = 15_000;

function useAged(updatedAt: number): boolean {
  const [agedAt, setAgedAt] = useState(0);
  useEffect(() => {
    if (updatedAt === 0) return;
    const timer = setTimeout(() => setAgedAt(updatedAt), Math.max(0, updatedAt + CREW_FRESH_MS - Date.now()) + 1);
    return () => clearTimeout(timer);
  }, [updatedAt]);
  return updatedAt !== 0 && agedAt === updatedAt;
}

export function RunCrew({ run }: { run: Pick<Run, "project" | "id"> }) {
  const t = useTranslations("runs.detail.crew");
  const id = useId();
  const found = useQuery({
    queryKey: ["projects", run.project, "runs", run.id, "crew"] as const,
    queryFn: ({ signal }) =>
      call(browserApi().GET("/v1/projects/{project}/runs/{run_id}/crew", { params: { path: { project: run.project, run_id: run.id } }, signal })),
    staleTime: CREW_FRESH_MS,
    retry: false,
  });
  const aged = useAged(found.dataUpdatedAt);
  const denied = found.isError && isApiError(found.error) && ["unauthorized", "forbidden", "not_found"].includes(found.error.kind);
  if (denied) return null;
  const crew = found.data;
  const stale = found.isError && crew !== undefined;
  if (found.isError && (!crew || !hasCrew(crew))) {
    return (
      <Frame id={id} title={t("title")}>
        <div className="flex flex-col items-start gap-3" role="alert" data-testid="run-crew-error">
          <p className="flex items-start gap-2 text-sm text-danger">
            <WifiOff className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            {t("loadFailed")}
          </p>
          <Button type="button" variant="outline" size="sm" disabled={found.isFetching} onClick={() => void found.refetch()} data-testid="run-crew-retry">
            <RotateCw aria-hidden="true" />
            {t("retry")}
          </Button>
        </div>
      </Frame>
    );
  }
  if (!crew || !hasCrew(crew)) return null;
  const asked = crewOrder(crew.asked);
  const trace = crew.trace;
  const historical = !stale && aged && (crew.asked_by?.needs_person === true || asked.some((row) => row.needs_person));
  const readAt = new Date(found.dataUpdatedAt).toISOString();
  const [neededBefore, neededAfter] = t.raw("neededAtRead").split("{ago}");
  return (
    <Frame id={id} title={t("title")} stale={stale}>
      {stale ? (
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-danger" role="status" data-testid="run-crew-stale">
          <WifiOff className="size-3.5 shrink-0" aria-hidden="true" />
          <span className="min-w-0 flex-1">{t("stale")}</span>
          <Button type="button" variant="ghost" size="sm" className="h-7 text-danger" disabled={found.isFetching} onClick={() => void found.refetch()} data-testid="run-crew-retry">
            <RotateCw aria-hidden="true" />
            {t("retry")}
          </Button>
        </p>
      ) : null}
      {historical ? (
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground" role="status" data-testid="run-crew-historical">
          <CircleAlert className="size-3.5 shrink-0" aria-hidden="true" />
          <span className="min-w-0 flex-1">{neededBefore}
            <Ago value={readAt} never="" />
            {neededAfter}</span>
          <Button type="button" variant="ghost" size="sm" className="h-7" disabled={found.isFetching} onClick={() => void found.refetch()} data-testid="run-crew-reread">
            <RotateCw aria-hidden="true" />
            {t("reread")}
          </Button>
        </p>
      ) : null}
        {crew.asked_by ? (
          <Part title={t("askedBy")} testId="run-crew-asked-by">
            <Row row={crew.asked_by} stale={stale} historical={historical} />
          </Part>
        ) : null}
        {asked.length > 0 ? (
          <Part title={t("asked")} testId="run-crew-asked">
            {asked.map((row) => (
              <Row key={row.run_id} row={row} outcome={row} stale={stale} historical={historical} />
            ))}
          </Part>
        ) : null}
        {trace || crew.orchestrator_threads.length > 0 ? (
          <Part title={t("trace")} testId="run-crew-trace">
            {trace ? (
              <li className="flex min-w-0 flex-col gap-1.5 text-[13px] leading-[18px]">
                <span className="min-w-0 [overflow-wrap:anywhere]">{t("traceOf", { id: trace.id, system: trace.system })}</span>
                <span className="flex flex-wrap gap-2">
                  <Link
                    href={`/p/${encodeURIComponent(trace.project)}/systems/${encodeURIComponent(trace.system)}?mode=observe` as never}
                    className={cn(buttonVariants({ variant: "outline", size: "sm" }), "max-md:min-h-11")}
                    data-testid="run-crew-observe"
                  >
                    {t("openObserve")}
                  </Link>
                  {trace.work_chat_id ? (
                    <Link href={chatHref(trace.work_chat_id)} className={cn(buttonVariants({ variant: "outline", size: "sm" }), "max-md:min-h-11")} data-testid="run-crew-work-chat">
                      {t("openWorkChat")}
                    </Link>
                  ) : null}
                </span>
              </li>
            ) : null}
            {crew.orchestrator_threads.map((thread) => (
              <li key={thread.id} className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-[13px] leading-[18px]" data-testid="run-crew-thread">
                <span className="min-w-0 [overflow-wrap:anywhere]">{t("orchestrator", { rule: thread.rule })}</span>
                {thread.chat_id ? (
                  <Link href={chatHref(thread.chat_id, thread.root_id)} className="rounded-xs text-brand underline decoration-brand/40 underline-offset-4 hover:decoration-current max-md:py-3">
                    {t("openThread")}
                  </Link>
                ) : null}
              </li>
            ))}
          </Part>
        ) : null}
    </Frame>
  );
}

function Frame({ id, title, stale = false, children }: { id: string; title: string; stale?: boolean; children: React.ReactNode }) {
  return (
    <section className="flex min-w-0 flex-col rounded-md border bg-card shadow-raised" aria-labelledby={`${id}-title`} data-testid="run-crew" data-stale={stale ? "true" : undefined}>
      <div className="border-b px-4 py-3">
        <h2 id={`${id}-title`} className="text-[15px] leading-[22px] font-semibold">
          {title}
        </h2>
      </div>
      <div className="flex min-w-0 flex-col gap-4 px-4 py-3">{children}</div>
    </section>
  );
}

function Part({ title, testId, children }: { title: string; testId: string; children: React.ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5" data-testid={testId}>
      <h3 className="text-xs font-medium text-fg-subtle">{title}</h3>
      <ul className="flex min-w-0 flex-col divide-y">{children}</ul>
    </div>
  );
}

function Row({ row, outcome = null, stale = false, historical = false }: { row: CrewRun; outcome?: CrewAsked | null; stale?: boolean; historical?: boolean }) {
  const t = useTranslations("runs.detail.crew");
  const look = STATUS_LOOKS.run[row.state as RunStatus] ?? STATUS_LOOKS.run.queued;
  const past = row.needs_person && historical;
  const current = row.needs_person && !stale && !historical;
  const tone = current ? "attention" : look.tone;
  return (
    <li className="flex min-w-0 flex-col gap-1 py-2 first:pt-0 last:pb-0" data-testid="run-crew-row" data-run={row.run_id} data-state={row.state}>
      <div className="flex min-w-0 items-center gap-2 text-[13px] leading-[18px]">
        <span className={cn("inline-flex size-2 shrink-0 rounded-full bg-current", stale ? "opacity-40" : TONE_TEXT[tone])} aria-hidden="true" />
        <span className="sr-only">{stale ? t("lastRead") : past ? t("neededThen") : t("state", { state: row.needs_person ? t("needsPerson") : row.state })}</span>
        {row.agent ? <span className="shrink-0 font-mono text-xs text-foreground">@{row.agent}</span> : null}
        <span className="min-w-0 flex-1 truncate text-muted-foreground" title={row.goal ?? undefined}>
          {row.content_withheld ? t("withheld") : (row.goal ?? t("noGoal"))}
        </span>
        <span className="shrink-0 text-xs text-fg-subtle">
          <Ago value={row.at} never="" />
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        {current ? <StatusPill look={{ tone: "attention", icon: CircleAlert }} label={t("needsPerson")} /> : null}
        {past ? <StatusPill look={{ tone: "neutral", icon: CircleAlert }} label={t("neededThen")} /> : null}
        {outcome?.outcome ? (
          <StatusPill
            look={outcome.outcome === "met" ? { tone: "success", icon: CircleCheck } : { tone: "attention", icon: CircleAlert }}
            label={t(outcome.outcome === "met" ? "met" : "notMet")}
           
            data-outcome={outcome.outcome}
          />
        ) : null}
        <Link href={chatRunHref(row.project, row.run_id)} className="rounded-xs text-[13px] text-brand underline decoration-brand/40 underline-offset-4 hover:decoration-current max-md:py-3" data-testid="run-crew-open">
          {t("openRun")}
        </Link>
      </div>
      {outcome?.left ? (
        <p className="text-xs text-fg-subtle [overflow-wrap:anywhere]">
          {t("left")} {outcome.left}
        </p>
      ) : null}
    </li>
  );
}
