"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { Route } from "next";
import { useFormatter, useTranslations } from "next-intl";
import { useCallback, useMemo } from "react";

import { useWriteFailure, type WriteFailure } from "@/components/admin/notice";
import { notify } from "@/components/feedback/toast";
import { projectHref } from "@/components/shell/nav";
import { workerKeys } from "@/components/workers/queries";
import { browserApi } from "@/lib/api/browser";
import { isApiError } from "@/lib/api/errors";
import { LOGIN_PATH } from "@/lib/config";
import { planKeys } from "@/lib/plan-queries";
import { whoamiQuery } from "@/lib/queries";

import { isSystemDispatched, type PlanRunOutcome, planTraceHref } from "./plan-run-outcome";

import {
  type AuthorRunRequest,
  controlRun,
  dispatchAuthorRun,
  dispatchPlanRun,
  dispatchRuns,
  type DispatchRequest,
  type PlanRunRequest,
  type Run,
  type RunControl,
  runChatHref,
  runHref,
  runKey,
  runKeys,
} from "./queries";
import type { RunViewer } from "./run-model";
import type { Viewer } from "./runs-table";

export function useDispatch(project: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: DispatchRequest) => dispatchRuns(browserApi(), project, body),
    onError: (error) => {
      if (isApiError(error) && error.kind === "unauthorized") window.location.assign(LOGIN_PATH);
    },
    onSettled: (_data, _error, body) =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: runKeys.all(project) }),
        queryClient.invalidateQueries({ queryKey: planKeys.one(project, body.plan_id) }),
        queryClient.invalidateQueries({ queryKey: workerKeys.all }),
      ]),
  });
}

export function useDispatchPlanRun(project: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: PlanRunRequest) => dispatchPlanRun(browserApi(), project, body),
    onError: (error) => {
      if (isApiError(error) && error.kind === "unauthorized") window.location.assign(LOGIN_PATH);
    },
    onSettled: (_data, _error, body) =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: runKeys.all(project) }),
        queryClient.invalidateQueries({ queryKey: planKeys.one(project, body.plan_id) }),
        queryClient.invalidateQueries({ queryKey: workerKeys.all }),
      ]),
  });
}

export function useDispatchAuthorRun(project: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: AuthorRunRequest) => dispatchAuthorRun(browserApi(), project, body),
    onError: (error) => {
      if (isApiError(error) && error.kind === "unauthorized") window.location.assign(LOGIN_PATH);
    },
    onSettled: (_data, _error, body) =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: runKeys.all(project) }),
        body.plan_id ? queryClient.invalidateQueries({ queryKey: planKeys.one(project, body.plan_id) }) : null,
        queryClient.invalidateQueries({ queryKey: workerKeys.all }),
      ]),
  });
}

export function useAuthorRunToast() {
  const t = useTranslations("runs.author.toast");
  const warn = useNoWorkerToast();
  return useCallback(
    (run: Run) => {
      notify({
        tone: "success",
        text: t("dispatched", { id: run.id }),
        description: run.plan_id ? t("reviseText", { plan: run.plan_id }) : t("newText"),
        link: { label: t("openChat"), href: runChatHref(run.project, run.id) },
      });
      warn([run]);
    },
    [t, warn],
  );
}

export function useCanDispatch(project: string): boolean {
  const { data } = useQuery(whoamiQuery(browserApi));
  const role = data?.grants.find((grant) => grant.project === project)?.role;
  return role === "writer" || role === "admin";
}

export function useViewer(): Viewer | null {
  const { data } = useQuery(whoamiQuery(browserApi));
  const login = data?.login;
  const admin = Boolean(data?.admin);
  // The same object while the viewer stays who they are, so a table built for them keeps its cells between refreshes.
  return useMemo(() => (login === undefined ? null : { login, admin }), [login, admin]);
}

function useNoWorkerToast() {
  const t = useTranslations("runs.toast");
  return useCallback(
    (runs: Run[]) => {
      for (const run of runs) {
        if (!run.warning) continue;
        notify({
          tone: "error",
          text: t("noWorker", { id: run.id }),
          description: run.warning,
          link: { label: t("openRun"), href: runHref(run.project, run.id) },
        });
      }
    },
    [t],
  );
}

export function useDispatchedToast() {
  const t = useTranslations("runs.toast");
  const format = useFormatter();
  const warn = useNoWorkerToast();
  return useCallback(
    (runs: Run[]) => {
      if (runs.length === 0) return;
      const ids = format.list(
        runs.map((run) => `#${run.id}`),
        { type: "conjunction" },
      );
      const [first] = runs;
      notify({
        tone: "success",
        text: t("dispatched", { count: runs.length, ids }),
        description: t("dispatchedText", { count: runs.length }),
        link:
          runs.length === 1
            ? { label: t("openRun"), href: runHref(first.project, first.id) }
            : { label: t("openRuns"), href: `${projectHref(first.project, "runs")}?state=active` as Route },
      });
      warn(runs);
    },
    [t, format, warn],
  );
}

export function usePlanRunToast() {
  const t = useTranslations("runs.planRun.toast");
  const warn = useNoWorkerToast();
  return useCallback(
    (outcome: PlanRunOutcome) => {
      if (isSystemDispatched(outcome)) {
        notify({
          tone: "success",
          text: t("system", { system: outcome.system }),
          description: t("systemText", { plan: outcome.plan_id, trace: outcome.trace_id }),
          link: { label: t("openTrace"), href: planTraceHref(outcome.project, outcome.system, outcome.trace_id) },
        });
        return;
      }
      notify({
        tone: "success",
        text: t("dispatched", { id: outcome.id }),
        description: t("dispatchedText", { plan: outcome.plan_id }),
        link: { label: t("openRun"), href: runHref(outcome.project, outcome.id) },
      });
      warn([outcome]);
    },
    [t, warn],
  );
}

export function useRunViewer(project: string): RunViewer | null {
  const { data } = useQuery(whoamiQuery(browserApi));
  if (!data) return null;
  const role = data.grants.find((grant) => grant.project === project)?.role ?? null;
  return {
    login: data.login,
    role: role === "reader" || role === "writer" || role === "admin" ? role : null,
    admin: Boolean(data.admin),
  };
}

export function useRunControl(run: Pick<Run, "project" | "id" | "plan_id">) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (action: RunControl) => controlRun(browserApi(), run.project, run.id, action),
    onError: (error) => {
      if (isApiError(error) && error.kind === "unauthorized") window.location.assign(LOGIN_PATH);
    },
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: runKey(run.project, run.id) }),
        queryClient.invalidateQueries({ queryKey: runKeys.all(run.project) }),
        queryClient.invalidateQueries({ queryKey: planKeys.one(run.project, run.plan_id) }),
      ]),
  });
}

export function useRunFailure() {
  const failure = useWriteFailure();
  const t = useTranslations("runs.detail.errors");
  return useCallback(
    (error: unknown, conflict?: string): WriteFailure => {
      const base = failure(error, { 403: t("forbidden"), 404: t("notFound"), 409: conflict ?? t("conflict") });
      if (base.status === 409 || base.status === 413) {
        const message = isApiError(error) ? error.info.message : "";
        return { ...base, text: base.status === 413 ? t("full") : base.text, detail: message ? t("apiMessage", { message }) : null };
      }
      return base;
    },
    [failure, t],
  );
}
