"use client";

import { useQuery } from "@tanstack/react-query";

import { notificationCountQuery } from "@/components/inbox/queries";
import { ACTIVE_STATES, IDLE_REFRESH_MS, type RunList, runsSummaryQuery } from "@/components/runs/queries";
import { type MachineFleet, machineFleet } from "@/lib/machines";
import { machinesQuery } from "@/components/workers/queries";
import { browserApi } from "@/lib/api/browser";
import { chatsQuery, LIST_IDLE_MS } from "@/lib/chat-keys";

import type { NavCount } from "./nav";

export function activeRunCount(list: Pick<RunList, "counts">): number {
  return ACTIVE_STATES.reduce((sum, state) => sum + list.counts[state], 0);
}

export function useOpenDecisions(): number | null {
  const { data } = useQuery(notificationCountQuery(browserApi));
  return data ? data.open_decisions + (data.open_proposals ?? 0) : null;
}

export function useActiveRuns(project: string | null): number | null {
  const { data } = useQuery({
    ...runsSummaryQuery(browserApi, project ?? ""),
    enabled: project !== null,
    refetchInterval: IDLE_REFRESH_MS,
  });
  return project !== null && data ? activeRunCount(data) : null;
}

export function useUnreadChats(): number | null {
  const { data } = useQuery({ ...chatsQuery(browserApi), refetchInterval: LIST_IDLE_MS });
  return data ? data.reduce((sum, chat) => sum + chat.unread, 0) : null;
}

export function useNavCounts(project: string | null): Record<NavCount, number | null> {
  return { openDecisions: useOpenDecisions(), activeRuns: useActiveRuns(project), unreadChats: useUnreadChats() };
}

export type FleetState = { status: "loading" } | { status: "error" } | { status: "ready"; fleet: MachineFleet };

export function useFleet(): FleetState {
  const { data, isError } = useQuery({ ...machinesQuery(browserApi), refetchInterval: IDLE_REFRESH_MS });
  if (data) return { status: "ready", fleet: machineFleet(data) };
  return isError ? { status: "error" } : { status: "loading" };
}
