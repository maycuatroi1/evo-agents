"use client";

import { useQuery } from "@tanstack/react-query";
import { ExternalLink } from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";
import { useEffect } from "react";

import { browserApi } from "@/lib/api/browser";
import { type ThreadWait, threadWaitsQuery } from "@/lib/chat-queries";
import { cn } from "@/lib/utils";

const DOT: Record<ThreadWait["state"], string> = {
  waiting: "bg-running",
  done: "bg-success-solid",
  failed: "bg-danger-solid",
  expired: "bg-attention-solid",
  stopped: "bg-neutral-solid",
};
const TEXT: Record<ThreadWait["state"], string> = {
  waiting: "text-running",
  done: "text-success",
  failed: "text-danger",
  expired: "text-attention",
  stopped: "text-muted-foreground",
};

export function ThreadWaits({ chatId, root, lastSeq }: { chatId: number; root: number; lastSeq: number }) {
  const t = useTranslations("chats.thread.waits");
  const { data, refetch } = useQuery(threadWaitsQuery(browserApi, chatId, root));
  useEffect(() => {
    void refetch();
  }, [lastSeq, refetch]);
  if (!data?.length) return null;
  return (
    <section aria-label={t("region")} className="flex max-h-[40%] min-w-0 flex-col gap-1.5 overflow-y-auto border-b bg-muted/40 px-4 py-2.5" data-testid="thread-waits">
      <h3 className="text-xs font-medium text-fg-subtle">{t("title")}</h3>
      <ul className="flex flex-col gap-2">
        {data.map((wait) => (
          <WaitItem key={wait.decision_id} wait={wait} />
        ))}
      </ul>
    </section>
  );
}

function WaitItem({ wait }: { wait: ThreadWait }) {
  const t = useTranslations("chats.thread.waits");
  const format = useFormatter();
  const time = (at: string) => format.dateTime(new Date(at), { dateStyle: "short", timeStyle: "short" });
  const name = wait.number !== null && wait.number !== undefined ? t("pull", { number: wait.number }) : wait.run_number !== null && wait.run_number !== undefined ? t("workflowRun", { id: wait.run_number }) : null;
  const progress = wait.jobs_total ? t("jobs", { done: wait.jobs_done ?? 0, total: wait.jobs_total }) : null;
  const ended = wait.ended_at ? t("ended", { time: time(wait.ended_at) }) : wait.until ? t("until", { time: time(wait.until) }) : null;
  return (
    <li className="flex min-w-0 flex-col gap-1" data-testid="thread-wait" data-decision-id={wait.decision_id} data-state={wait.state} data-kind={wait.kind}>
      <p className="flex min-w-0 items-start gap-2 text-sm leading-5">
        <span className={cn("mt-1.5 size-2 shrink-0 rounded-full", DOT[wait.state], wait.state === "waiting" && "animate-pulse")} aria-hidden="true" />
        <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{wait.reason}</span>
        <span role="status" className={cn("shrink-0 text-xs font-medium", TEXT[wait.state])} data-testid="thread-wait-state">
          {t(`state.${wait.state}`)}
        </span>
      </p>
      <p className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-0.5 pl-4 text-xs text-fg-subtle">
        <span>{t(`kind.${wait.kind}`)}</span>
        {wait.url && name ? (
          <a
            href={wait.url}
            target="_blank"
            rel="noreferrer"
            aria-label={t("open", { name: `${wait.repo ?? ""} ${name}`.trim() })}
            className="inline-flex min-h-6 items-center gap-1 rounded-xs text-brand underline-offset-2 hover:underline focus-visible:ring-2 focus-visible:ring-ring"
            data-testid="thread-wait-link"
          >
            {wait.repo ? `${wait.repo} ` : ""}
            {name}
            <ExternalLink className="size-3" aria-hidden="true" />
          </a>
        ) : null}
        {progress ? <span className="tabular-nums">{progress}</span> : null}
        <span>{t("since", { time: time(wait.started_at) })}</span>
        {ended ? <span>{ended}</span> : null}
      </p>
    </li>
  );
}
