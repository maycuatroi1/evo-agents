"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { browserApi } from "@/lib/api/browser";
import { isApiError } from "@/lib/api/errors";
import { LOGIN_PATH } from "@/lib/config";
import { confirmBaseline, loopKeys, resumeLoop, setLoopEnabled } from "@/lib/loop-queries";
import { mergeKeys } from "@/lib/merge-queue";
import { whoamiQuery } from "@/lib/queries";

export type LoopViewer = { login: string; admin: boolean };

export function useLoopViewer(project: string): LoopViewer | null {
  const { data } = useQuery(whoamiQuery(browserApi));
  if (!data) return null;
  const role = data.grants.find((grant) => grant.project === project)?.role ?? null;
  return { login: data.login, admin: role === "admin" };
}

function signInAgainOn401(error: unknown): void {
  if (isApiError(error) && error.kind === "unauthorized") window.location.assign(LOGIN_PATH);
}

export function useLoopSwitch(project: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ enabled, note }: { enabled: boolean; note: string }) => setLoopEnabled(browserApi(), project, enabled, note),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: loopKeys.all(project) }),
        queryClient.invalidateQueries({ queryKey: mergeKeys.all(project) }),
      ]),
    onError: signInAgainOn401,
  });
}

export function useLoopResume(project: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => resumeLoop(browserApi(), project),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: loopKeys.all(project) }),
    onError: signInAgainOn401,
  });
}

export function useConfirmBaseline(project: string, goal: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => confirmBaseline(browserApi(), project, goal),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: loopKeys.baseline(project, goal) }),
        queryClient.invalidateQueries({ queryKey: loopKeys.board(project) }),
        queryClient.invalidateQueries({ queryKey: loopKeys.all(project) }),
      ]),
    onError: signInAgainOn401,
  });
}
