"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import { browserApi } from "@/lib/api/browser";
import { isApiError } from "@/lib/api/errors";
import { LOGIN_PATH } from "@/lib/config";
import { whoamiQuery } from "@/lib/queries";

import { srsKeys } from "./api";
import type { Viewer } from "./model";

export function useSrsViewer(project: string): Viewer | null {
  const { data } = useQuery(whoamiQuery(browserApi));
  if (!data) return null;
  const role = data.grants.find((grant) => grant.project === project)?.role ?? null;
  return { login: data.login, role: role === "reader" || role === "writer" || role === "admin" ? role : null };
}

export function useDocumentRefresh(project: string, slug: string | null) {
  const queryClient = useQueryClient();
  return useCallback(async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: srsKeys.documents(project), exact: true }),
      queryClient.invalidateQueries({ queryKey: srsKeys.reviews(project), exact: true }),
      slug ? queryClient.invalidateQueries({ queryKey: srsKeys.document(project, slug) }) : Promise.resolve(),
    ]);
  }, [queryClient, project, slug]);
}

export function signInAgainOn401(error: unknown): void {
  if (isApiError(error) && error.kind === "unauthorized") window.location.assign(LOGIN_PATH);
}
