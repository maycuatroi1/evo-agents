"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import { browserApi } from "@/lib/api/browser";
import { isApiError } from "@/lib/api/errors";
import { LOGIN_PATH } from "@/lib/config";
import { whoamiQuery } from "@/lib/queries";

import { docsKeys } from "./api";
import type { Viewer } from "./model";

export function useDocsViewer(project: string): Viewer | null {
  const { data } = useQuery(whoamiQuery(browserApi));
  if (!data) return null;
  const role = data.grants.find((grant) => grant.project === project)?.role ?? null;
  return { login: data.login, role: role === "reader" || role === "writer" || role === "admin" ? role : null };
}

export function useDocumentRefresh(project: string) {
  const queryClient = useQueryClient();
  return useCallback(
    async (slug: string) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: docsKeys.documents(project), exact: true }),
        queryClient.invalidateQueries({ queryKey: docsKeys.folders(project) }),
        queryClient.invalidateQueries({ queryKey: docsKeys.document(project, slug) }),
      ]);
    },
    [queryClient, project],
  );
}

export function signInAgainOn401(error: unknown): void {
  if (isApiError(error) && error.kind === "unauthorized") window.location.assign(LOGIN_PATH);
}
