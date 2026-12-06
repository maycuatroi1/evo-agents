"use client";

import { useQuery } from "@tanstack/react-query";

import { browserApi } from "@/lib/api/browser";
import { isWait, onlyWaits, waitSubject, type WaitSubject } from "@/lib/waits";

import { type Decision, openDecisionsQuery } from "./decision-queries";
import { LIVE_REFRESH_MS, type Run } from "./queries";

export function useRunWait(run: Pick<Run, "id" | "project" | "state">): { decision: Decision; subject: WaitSubject } | null {
  const waiting = run.state === "waiting" || run.state === "parked";
  const { data } = useQuery({ ...openDecisionsQuery(browserApi, run.project, run.id), enabled: waiting, refetchInterval: LIVE_REFRESH_MS });
  const open = data?.decisions ?? [];
  if (!waiting || !onlyWaits(open)) return null;
  const decision = open.find(isWait);
  return decision ? { decision, subject: waitSubject(decision.waiting_on, decision.wake_at ?? null) } : null;
}
