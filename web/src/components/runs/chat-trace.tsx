"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useMemo } from "react";

import type { RunTraceProps } from "@/components/message-cards";
import { Skeleton } from "@/components/ui/skeleton";
import { browserApi } from "@/lib/api/browser";

import { LIVE_REFRESH_MS, RECENT_EVENTS, runEvents, runKey } from "./queries";
import { eventsOfAgent } from "./run-tasks";
import { groupByIntent } from "./trace-groups";
import { buildTrace } from "./trace-model";
import { DelegationLine, GroupLine } from "./trace-preview";

/** The latest rows of the compact trace. */
const ROWS = 8;

/**
 * The run's latest events: its first page, and when the log is longer, its last RECENT_EVENTS instead. A log whose
 * events the hub pruned reads as none while its `last_seq` still counts them.
 */
async function latestEvents(project: string, id: number, signal: AbortSignal) {
  const first = await runEvents(browserApi(), project, id, 0, signal);
  if (!first.more) return first;
  return runEvents(browserApi(), project, id, Math.max(0, first.last_seq - RECENT_EVENTS), signal);
}

/**
 * A chat run's compact trace, under its turn line in the thread (`chats/turn-line.tsx`, through `message-cards.tsx`):
 * its latest groups of tool calls as the run page's trace names them, read once it opens and every 5 seconds while
 * the run works. A pruned log says so instead of "No tool call yet".
 */
export function ChatTrace({ project, runId, active }: RunTraceProps) {
  const t = useTranslations("chats.message.turn");
  const read = useQuery({
    queryKey: [...runKey(project, runId), "chat-trace"] as const,
    queryFn: ({ signal }) => latestEvents(project, runId, signal),
    refetchInterval: active ? LIVE_REFRESH_MS : false,
  });
  const rows = useMemo(() => {
    const items = groupByIntent(buildTrace(eventsOfAgent(read.data?.events ?? [], null)));
    return items.filter((item) => item.type === "group" || item.type === "delegation").slice(-ROWS);
  }, [read.data]);
  if (read.isPending) {
    return (
      <div className="flex flex-col gap-2 py-1" aria-busy="true" aria-label={t("traceLoading")} data-testid="chat-trace-loading">
        <Skeleton className="h-4 w-2/3" />
        <Skeleton className="h-4 w-1/2" />
      </div>
    );
  }
  if (read.isError) return <p className="text-xs text-danger">{t("traceFailed")}</p>;
  if (rows.length === 0) {
    const pruned = read.data.events.length === 0 && read.data.last_seq > 0;
    return (
      <p className="text-xs text-muted-foreground" data-testid={pruned ? "chat-trace-pruned" : "chat-trace-empty"}>
        {pruned ? t("pruned") : t("traceEmpty")}
      </p>
    );
  }
  return (
    <ol className="flex flex-col divide-y" data-testid="chat-trace">
      {rows.map((item) => (
        <li key={item.key} className="flex min-w-0 items-start gap-2.5 py-2" data-type={item.type}>
          {item.type === "group" ? <GroupLine group={item} active={active} /> : <DelegationLine item={item} active={active} />}
        </li>
      ))}
    </ol>
  );
}
