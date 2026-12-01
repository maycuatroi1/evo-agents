"use client";

import { useQuery } from "@tanstack/react-query";

import { notificationCountQuery } from "@/components/inbox/queries";
import { ACTIVE_STATES, IDLE_REFRESH_MS, type RunList, runsSummaryQuery } from "@/components/runs/queries";
import { type MachineFleet, machineFleet } from "@/lib/machines";
import { machinesQuery } from "@/components/workers/queries";
import { browserApi } from "@/lib/api/browser";
import { chatsQuery, LIST_IDLE_MS } from "@/lib/chat-keys";

import type { NavCount } from "./nav";

/**
 * What the shell counts: the bell's count (every 10 seconds), the runs summary of the project (every 30 seconds in
 * the shell; the Runs and Plans pages poll every 5 seconds while a run is active), the visitor's machines (every 30
 * seconds) and the visitor's chats (every 30 seconds; the Chats pages ask every 10).
 */

/** Runs of the project in an active state (`runs.ACTIVE_STATES`): queued, held by a worker, or waiting on a person. */
export function activeRunCount(list: Pick<RunList, "counts">): number {
  return ACTIVE_STATES.reduce((sum, state) => sum + list.counts[state], 0);
}

/** The decisions and the Curator's proposals waiting for the visitor's answer; null until the hub has said. */
export function useOpenDecisions(): number | null {
  const { data } = useQuery(notificationCountQuery(browserApi));
  return data ? data.open_decisions + (data.open_proposals ?? 0) : null;
}

/** The project's active runs; null outside a project, until the hub has said, or when the visitor may not list them. */
export function useActiveRuns(project: string | null): number | null {
  const { data } = useQuery({
    ...runsSummaryQuery(browserApi, project ?? ""),
    enabled: project !== null,
    refetchInterval: IDLE_REFRESH_MS,
  });
  return project !== null && data ? activeRunCount(data) : null;
}

/** The messages of others in the visitor's chats that they have not read; null until the hub has said. */
export function useUnreadChats(): number | null {
  const { data } = useQuery({ ...chatsQuery(browserApi), refetchInterval: LIST_IDLE_MS });
  return data ? data.reduce((sum, chat) => sum + chat.unread, 0) : null;
}

/** The value of each kind of count in the sidebar. */
export function useNavCounts(project: string | null): Record<NavCount, number | null> {
  return { openDecisions: useOpenDecisions(), activeRuns: useActiveRuns(project), unreadChats: useUnreadChats() };
}

export type FleetState = { status: "loading" } | { status: "error" } | { status: "ready"; fleet: MachineFleet };

/** The visitor's machines as the fleet line shows them (GET /v1/machines: those of their workers, every one for an admin). */
export function useFleet(): FleetState {
  const { data, isError } = useQuery({ ...machinesQuery(browserApi), refetchInterval: IDLE_REFRESH_MS });
  if (data) return { status: "ready", fleet: machineFleet(data) };
  return isError ? { status: "error" } : { status: "loading" };
}
