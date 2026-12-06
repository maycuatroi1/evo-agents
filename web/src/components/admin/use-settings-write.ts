"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";

import { browserApi } from "@/lib/api/browser";
import type { ApiClient } from "@/lib/api/client";
import { isApiError } from "@/lib/api/errors";
import { LOGIN_PATH } from "@/lib/config";
import { settingsKeys } from "@/lib/hub-settings";

export function useSettingsWrite<TArgs, TResult>(
  write: (api: ApiClient, args: TArgs) => Promise<TResult>,
  { refresh = false }: { refresh?: boolean } = {},
) {
  const queryClient = useQueryClient();
  const router = useRouter();
  return useMutation({
    mutationFn: (args: TArgs) => write(browserApi(), args),
    onError: (error) => {
      if (isApiError(error) && error.kind === "unauthorized") window.location.assign(LOGIN_PATH);
    },
    onSettled: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["admin", "settings"] }),
        queryClient.invalidateQueries({ queryKey: settingsKeys.branding }),
        queryClient.invalidateQueries({ queryKey: settingsKeys.features }),
      ]);
      if (refresh) router.refresh();
    },
  });
}
