"use client";

import { type QueryClient, useQuery } from "@tanstack/react-query";

import { inboxKeys, type NotificationCount, notificationCountQuery } from "@/components/inbox/queries";
import { ACTIVE_STATES, IDLE_REFRESH_MS, type RunList, runsSummaryQuery } from "@/components/runs/queries";
import { type MachineFleet, machineFleet } from "@/lib/machines";
import { machinesQuery } from "@/components/workers/queries";
import { browserApi } from "@/lib/api/browser";
import { chatsQuery, LIST_IDLE_MS } from "@/lib/chat-keys";

import type { NavCount } from "./nav";

export function activeRunCount(list: Pick<RunList, "counts">): number {
  return ACTIVE_STATES.reduce((sum, state) => sum + list.counts[state], 0);
}

export function needsYouOf(count: Pick<NotificationCount, "needs_you"> | undefined): number | null {
  return count ? count.needs_you : null;
}

export function badgeOf(count: Pick<NotificationCount, "needs_you_unread"> | undefined): number | null {
  return count ? count.needs_you_unread : null;
}

function useNotificationCount(refetchInterval?: () => number): NotificationCount | undefined {
  const { data } = useQuery({
    ...notificationCountQuery(browserApi),
    ...(refetchInterval ? { refetchInterval, refetchIntervalInBackground: true } : {}),
  });
  return data;
}

export function useNeedsYou(refetchInterval?: () => number): number | null {
  return needsYouOf(useNotificationCount(refetchInterval));
}

export function useNeedsYouBadge(refetchInterval?: () => number): number | null {
  return badgeOf(useNotificationCount(refetchInterval));
}

export function refreshNeedsYou(client: QueryClient): Promise<void> {
  return client.invalidateQueries({ queryKey: inboxKeys.count });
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
  return { openDecisions: useNeedsYouBadge(), activeRuns: useActiveRuns(project), unreadChats: useUnreadChats() };
}

export type FleetState = { status: "loading" } | { status: "error" } | { status: "ready"; fleet: MachineFleet };

export function useFleet(): FleetState {
  const { data, isError } = useQuery({ ...machinesQuery(browserApi), refetchInterval: IDLE_REFRESH_MS });
  if (data) return { status: "ready", fleet: machineFleet(data) };
  return isError ? { status: "error" } : { status: "loading" };
}
