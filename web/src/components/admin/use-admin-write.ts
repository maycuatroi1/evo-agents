"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import { workerKeys } from "@/components/workers/queries";
import { browserApi } from "@/lib/api/browser";
import type { ApiClient } from "@/lib/api/client";
import { isApiError } from "@/lib/api/errors";
import { LOGIN_PATH } from "@/lib/config";
import { queryKeys } from "@/lib/queries";

import { adminKeys } from "./data";

export function useAdminWrite<TArgs, TResult>(write: (api: ApiClient, args: TArgs) => Promise<TResult>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (args: TArgs) => write(browserApi(), args),
    onError: (error) => {
      if (isApiError(error) && error.kind === "unauthorized") window.location.assign(LOGIN_PATH);
    },
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: adminKeys.all }),
        queryClient.invalidateQueries({ queryKey: queryKeys.projects }),
        queryClient.invalidateQueries({ queryKey: queryKeys.whoami }),
        queryClient.invalidateQueries({ queryKey: workerKeys.all }),
      ]),
  });
}
