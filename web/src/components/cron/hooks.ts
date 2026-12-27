"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useFormatter } from "next-intl";
import { useCallback, useState } from "react";

import { useWriteFailure, type WriteFailure } from "@/components/feedback/notice";
import { browserApi } from "@/lib/api/browser";
import { isApiError } from "@/lib/api/errors";
import { LOGIN_PATH } from "@/lib/config";
import { whoamiQuery } from "@/lib/queries";

import { cronKeys } from "./queries";

export function useCronWriter(project: string): boolean {
  const { data } = useQuery(whoamiQuery(browserApi));
  const role = data?.grants.find((grant) => grant.project === project)?.role ?? null;
  return role === "writer" || role === "admin";
}

type Overrides = Parameters<ReturnType<typeof useWriteFailure>>[1];

export function useCronWrite<T>(project: string) {
  const queryClient = useQueryClient();
  const failure = useWriteFailure();
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<WriteFailure | null>(null);
  const run = useCallback(
    async (write: () => Promise<T>, done: (written: T) => void, overrides: Overrides = {}): Promise<WriteFailure | null> => {
      setBusy(true);
      setRefused(null);
      let failed: WriteFailure | null = null;
      try {
        done(await write());
      } catch (error) {
        if (isApiError(error) && error.kind === "unauthorized") window.location.assign(LOGIN_PATH);
        failed = failure(error, overrides);
        setRefused(failed);
      } finally {
        setBusy(false);
        await queryClient.invalidateQueries({ queryKey: cronKeys.all(project) });
      }
      return failed;
    },
    [failure, project, queryClient],
  );
  const clear = useCallback(() => setRefused(null), []);
  return { busy, refused, run, clear };
}

export function useCronCost() {
  const format = useFormatter();
  return (value: number) => format.number(value, { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 4 });
}
