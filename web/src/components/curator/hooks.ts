"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useCallback } from "react";

import { useWriteFailure, type WriteFailure } from "@/components/admin/notice";
import { inboxKeys } from "@/components/inbox/queries";
import { browserApi } from "@/lib/api/browser";
import { isApiError } from "@/lib/api/errors";
import { LOGIN_PATH } from "@/lib/config";
import { queryKeys, whoamiQuery } from "@/lib/queries";

import { type CuratorRights, curatorRights } from "./model";
import {
  answerProposal,
  type CharterWrite,
  type CuratorStatus,
  curatorKeys,
  pauseCurator,
  type Proposal,
  type ProposalAnswer,
  proposalQuery,
  resumeCurator,
  writeCharter,
} from "./queries";

export function useCuratorViewer(project: string): { login: string; role: string | null } | null {
  const { data } = useQuery(whoamiQuery(browserApi));
  if (!data) return null;
  return { login: data.login, role: data.grants.find((grant) => grant.project === project)?.role ?? null };
}

export function useCuratorRights(project: string, status: Pick<CuratorStatus, "schedules"> | null): CuratorRights {
  return curatorRights(status, useCuratorViewer(project));
}

function unauthorized(error: unknown): boolean {
  if (isApiError(error) && error.kind === "unauthorized") {
    window.location.assign(LOGIN_PATH);
    return true;
  }
  return false;
}

export function usePauseCurator(project: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (pause: boolean) => (pause ? pauseCurator(browserApi(), project) : resumeCurator(browserApi(), project)),
    onError: unauthorized,
    onSuccess: (status) => queryClient.setQueryData(curatorKeys.status(project), status),
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: curatorKeys.all(project) }),
        queryClient.invalidateQueries({ queryKey: queryKeys.overview }),
        queryClient.invalidateQueries({ queryKey: ["projects", project, "runs"] }),
      ]),
  });
}

export function useWriteCharter(project: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CharterWrite) => writeCharter(browserApi(), project, body),
    onError: unauthorized,
    onSuccess: (charter) => queryClient.setQueryData(curatorKeys.charter(project, null), charter),
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: curatorKeys.all(project) }),
        queryClient.invalidateQueries({ queryKey: queryKeys.overview }),
      ]),
  });
}

export function useAnswerProposal(
  project: string,
  id: number,
  { onConflict }: { onConflict?: (fresh: Proposal) => void } = {},
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ProposalAnswer) => answerProposal(browserApi(), project, id, body),
    onError: async (error) => {
      if (unauthorized(error)) return;
      if (isApiError(error) && error.status === 409) {
        const fresh = await queryClient.fetchQuery({ ...proposalQuery(browserApi, project, id), staleTime: 0 }).catch(() => null);
        if (fresh) onConflict?.(fresh);
      }
    },
    onSuccess: (answered) => queryClient.setQueryData(curatorKeys.proposal(project, id), answered),
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: curatorKeys.proposals(project) }),
        queryClient.invalidateQueries({ queryKey: curatorKeys.status(project) }),
        queryClient.invalidateQueries({ queryKey: curatorKeys.all(project), predicate: (query) => query.queryKey[3] === "nights" }),
        queryClient.invalidateQueries({ queryKey: inboxKeys.all }),
        queryClient.invalidateQueries({ queryKey: queryKeys.overview }),
      ]),
  });
}

export function useCuratorFailure() {
  const failure = useWriteFailure();
  const t = useTranslations("curator.errors");
  return useCallback(
    (error: unknown, what: "pause" | "charter" | "answer"): WriteFailure => {
      const base = failure(error, { 403: t(`forbidden.${what}`), 404: t("notFound"), 409: t(`conflict.${what}`) });
      if (base.status === 403 || base.status === 409 || base.status === 413) {
        const message = isApiError(error) ? error.info.message : "";
        return { ...base, detail: message ? t("apiMessage", { message }) : null };
      }
      return base;
    },
    [failure, t],
  );
}
