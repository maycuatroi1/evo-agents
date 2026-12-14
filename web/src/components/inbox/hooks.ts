"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { Route } from "next";
import { useTranslations } from "next-intl";
import { useCallback } from "react";

import { useWriteFailure, type WriteFailure } from "@/components/admin/notice";
import { runKeys, runQuery, runTerminalHref } from "@/components/runs/queries";
import { isOpenState, terminalAccess } from "@/components/runs/terminal-model";
import { workerQuery } from "@/components/workers/queries";
import { browserApi } from "@/lib/api/browser";
import { isApiError } from "@/lib/api/errors";
import { LOGIN_PATH } from "@/lib/config";
import { planKeys } from "@/lib/plan-queries";
import { overviewQuery, queryKeys, whoamiQuery } from "@/lib/queries";

import {
  type AnswerRequest,
  answerDecision,
  type Decision,
  decisionKeys,
  decisionQuery,
  inboxKeys,
  markNotificationsRead,
  markNotificationsUnread,
} from "./queries";

export function useInboxViewer(): { login: string | null; projects: string[]; adminOf: string[] } {
  const { data } = useQuery(whoamiQuery(browserApi));
  const grants = data ? data.grants.filter((grant) => data.show_sandbox || !grant.sandboxed) : [];
  const adminOf = grants.filter((grant) => grant.role === "admin").map((grant) => grant.project);
  return { login: data?.login ?? null, projects: grants.map((grant) => grant.project), adminOf };
}

export function useMarkRead() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (target: { ids: number[] } | { all: true }) => markNotificationsRead(browserApi(), target),
    onError: (error) => {
      if (isApiError(error) && error.kind === "unauthorized") window.location.assign(LOGIN_PATH);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: inboxKeys.all }),
  });
}

export function useMarkUnread() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (ids: number[]) => markNotificationsUnread(browserApi(), ids),
    onError: (error) => {
      if (isApiError(error) && error.kind === "unauthorized") window.location.assign(LOGIN_PATH);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: inboxKeys.all }),
  });
}

export type AnswerHandlers = {
  onAnswered?: (answered: Decision) => void;
  onFailed?: (error: unknown) => void;
  onConflict?: (fresh: Decision) => void;
};

export function useAnswerEffects(decision: Pick<Decision, "id" | "project" | "plan_id">, { onAnswered, onFailed, onConflict }: AnswerHandlers) {
  const queryClient = useQueryClient();
  const keys = decisionKeys(decision.project);
  return {
    failed: async (error: unknown) => {
      if (isApiError(error) && error.kind === "unauthorized") {
        window.location.assign(LOGIN_PATH);
        return;
      }
      onFailed?.(error);
      if (isApiError(error) && error.status === 409) {
        const fresh = await queryClient.fetchQuery({ ...decisionQuery(browserApi, decision.project, decision.id), staleTime: 0 }).catch(() => null);
        if (fresh) onConflict?.(fresh);
      }
    },
    answered: (answered: Decision) => {
      queryClient.setQueryData(keys.one(decision.id), answered);
      onAnswered?.(answered);
    },
    settled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.all }),
        queryClient.invalidateQueries({ queryKey: inboxKeys.all }),
        queryClient.invalidateQueries({ queryKey: queryKeys.overview }),
        queryClient.invalidateQueries({ queryKey: runKeys.all(decision.project) }),
        decision.plan_id !== null ? queryClient.invalidateQueries({ queryKey: planKeys.one(decision.project, decision.plan_id) }) : null,
      ]),
  };
}

export function useAnswerDecision(decision: Pick<Decision, "id" | "project" | "plan_id">, handlers: AnswerHandlers = {}) {
  const effects = useAnswerEffects(decision, handlers);
  return useMutation({
    mutationFn: (body: AnswerRequest) => answerDecision(browserApi(), decision.project, decision.id, body),
    onError: effects.failed,
    onSuccess: effects.answered,
    onSettled: effects.settled,
  });
}

export function useDecisionRunTitle(decision: Pick<Decision, "project" | "run_id" | "plan_id">): string | null {
  const run = useQuery({ ...runQuery(browserApi, decision.project, decision.run_id), enabled: decision.plan_id === null, refetchInterval: false });
  return decision.plan_id === null ? (run.data?.title ?? null) : null;
}

export function useParksAt(decision: Pick<Decision, "id" | "project" | "state" | "run_state">, known?: string | null): string | null {
  const waits = decision.state === "open" && (decision.run_state === "waiting" || decision.run_state === "parked");
  const { data } = useQuery({
    ...overviewQuery(browserApi),
    enabled: waits && known === undefined,
    staleTime: 0, // read when the run starts to wait, since it was null while the agent worked
    select: (overview) => overview.open_decisions.find((item) => item.id === decision.id && item.project === decision.project)?.parks_at ?? null,
  });
  if (!waits) return null;
  return known !== undefined ? known : (data ?? null);
}

export function useDecisionTerminalHref(decision: Pick<Decision, "project" | "run_id" | "run_state" | "owner" | "state">): Route | null {
  const { login } = useInboxViewer();
  const owner = login !== null && login === decision.owner;
  const candidate = owner && decision.state === "open" && isOpenState(decision.run_state);
  const run = useQuery({ ...runQuery(browserApi, decision.project, decision.run_id), enabled: candidate });
  const workerId = run.data?.worker_id ?? null;
  const worker = useQuery({
    ...workerQuery(browserApi, workerId ?? 0),
    enabled: candidate && workerId !== null,
    refetchInterval: false, // its owner and whether it allows the terminal are fixed when it registers
  });
  if (!candidate || !run.data) return null;
  const access = terminalAccess(run.data, login === null ? null : { login }, worker.data);
  return access?.open ? runTerminalHref(decision.project, decision.run_id) : null;
}

export function useAnswerFailure() {
  const failure = useWriteFailure();
  const t = useTranslations("inbox.errors");
  return useCallback(
    (error: unknown, decision: Pick<Decision, "owner" | "run_id" | "project">): WriteFailure => {
      const base = failure(error, {
        403: t("forbidden", { owner: decision.owner, run: decision.run_id, project: decision.project }),
        404: t("notFound"),
        409: t("conflict"),
      });
      if (base.status === 403 || base.status === 409) {
        const message = isApiError(error) ? error.info.message : "";
        return { ...base, detail: message ? t("apiMessage", { message }) : null };
      }
      return base;
    },
    [failure, t],
  );
}

export function useReadFailure() {
  const failure = useWriteFailure();
  const t = useTranslations("inbox.errors");
  return useCallback((error: unknown): WriteFailure => failure(error, { 403: t("readForbidden"), 404: t("readGone"), 409: t("readGone") }), [failure, t]);
}
