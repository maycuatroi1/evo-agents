"use client";

import {
  type DehydratedState,
  hydrate,
  type QueryClient,
  HydrationBoundary as QueryHydrationBoundary,
  useQueryClient,
} from "@tanstack/react-query";
import { type ReactNode, useMemo } from "react";

export function emptyEntries(client: QueryClient, state: DehydratedState): DehydratedState["queries"] {
  const cache = client.getQueryCache();
  return state.queries.filter((query) => {
    const existing = cache.get(query.queryHash);
    return existing !== undefined && existing.state.data === undefined && query.state.data !== undefined;
  });
}

export function HydrationBoundary({ state, children }: { state: DehydratedState; children: ReactNode }) {
  const client = useQueryClient();
  // In render, like TanStack's own hydration of new entries; idempotent, as an entry filled once is no longer empty.
  useMemo(() => {
    const queries = emptyEntries(client, state);
    if (queries.length > 0) hydrate(client, { queries });
  }, [client, state]);
  return <QueryHydrationBoundary state={state}>{children}</QueryHydrationBoundary>;
}
