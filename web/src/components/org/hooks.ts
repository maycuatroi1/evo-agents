"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useCallback, useState, useSyncExternalStore } from "react";

import { useWriteFailure, type WriteFailure } from "@/components/feedback/notice";
import { notify } from "@/components/feedback/toast";
import { browserApi } from "@/lib/api/browser";
import { isApiError } from "@/lib/api/errors";
import { LOGIN_PATH } from "@/lib/config";

import { utcDay } from "./model";
import { orgKeys, type OrgWrite, writeOrg } from "./queries";

function signInAgainOn401(error: unknown) {
  if (isApiError(error) && error.kind === "unauthorized") window.location.assign(LOGIN_PATH);
}

export function useOrgWrite() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (write: OrgWrite) => writeOrg(browserApi(), write),
    onError: signInAgainOn401,
    onSettled: () => queryClient.invalidateQueries({ queryKey: orgKeys.all }),
  });
}

export function useOrgFailure() {
  const failure = useWriteFailure();
  const t = useTranslations("org.errors");
  return useCallback(
    (error: unknown): WriteFailure => {
      const info = isApiError(error) ? error.info : null;
      const failed = failure(error, { 403: t("forbidden"), 404: t("notFound"), 409: t("conflict"), 422: t("invalid") });
      const status = info?.status ?? 0;
      const refused = status === 403 || status === 404 || status === 409 || status === 422;
      return refused && info?.message ? { ...failed, detail: t("hubReason", { message: info.message }) } : failed;
    },
    [failure, t],
  );
}

export function useOrgSubmit() {
  const write = useOrgWrite();
  const failure = useOrgFailure();
  const [error, setError] = useState<WriteFailure | null>(null);
  const run = useCallback(
    async (change: OrgWrite, success: string): Promise<boolean> => {
      setError(null);
      try {
        await write.mutateAsync(change);
      } catch (caught) {
        setError(failure(caught));
        return false;
      }
      notify({ tone: "success", text: success });
      return true;
    },
    [write, failure],
  );
  return { run, pending: write.isPending, error };
}

const noChange = () => () => {};
const today = () => utcDay(Date.now());
const notYet = () => null;

export function useToday(): string | null {
  return useSyncExternalStore(noChange, today, notYet);
}
