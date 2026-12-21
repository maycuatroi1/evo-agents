"use client";

import { type QueryKey, useQuery, type UseQueryOptions } from "@tanstack/react-query";
import { useState } from "react";

import { useLiveQuery } from "@/components/live/live-context";
import { type HubQueryState, keepsStaleData } from "@/components/states/query-view";
import type { ApiError, ApiErrorInfo } from "@/lib/api/errors";

export function usePagedQuery<T, K extends QueryKey>(
  options: UseQueryOptions<T, ApiError, T, K>,
  initialError: ApiErrorInfo | null = null,
  { live = false }: { live?: boolean } = {},
): { state: HubQueryState<T>; stale: boolean } {
  const [serverError, setServerError] = useState(initialError);
  const enabled = serverError === null && options.enabled !== false;
  const query = useQuery({ ...options, enabled });
  useLiveQuery(options, live && enabled);
  if (serverError) return { state: { status: "error", error: serverError, retry: () => setServerError(null) }, stale: false };
  if (query.isSuccess) return { state: { status: "success", data: query.data }, stale: query.isPlaceholderData };
  if (keepsStaleData(query, live)) return { state: { status: "success", data: query.data as T }, stale: false };
  if (query.isError) return { state: { status: "error", error: query.error.info, retry: () => void query.refetch() }, stale: false };
  return { state: { status: "loading" }, stale: false };
}
