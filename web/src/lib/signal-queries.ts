import { queryOptions } from "@tanstack/react-query";
import type { Route } from "next";

import { call } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

type Schemas = components["schemas"];
export type SignalKey = Schemas["SignalKey"];
export type Signal = Schemas["Signal"];
export type SignalKind = SignalKey["kind"];

export const MAX_SIGNALS = 1_000;
export const MAX_TENANT_CHARS = 100;
export const SIGNAL_KEY_NAME = /^[a-z][a-z0-9_]*(\.[a-z0-9_]+){1,5}$/;

export type SignalsFilter = {
  key: string | null;
  tenant: string | null;
  since: string | null;
  limit: number;
};

export const signalKeys = {
  all: (project: string) => ["projects", project, "signals"] as const,
  keys: (project: string) => [...signalKeys.all(project), "keys"] as const,
  list: (project: string, filter: SignalsFilter) => [...signalKeys.all(project), "list", filter] as const,
};

export const signalKeysQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: signalKeys.keys(project),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/signal-keys", { params: { path: { project } }, signal })),
  });

export const signalsQuery = (api: ApiSource, project: string, filter: SignalsFilter) =>
  queryOptions({
    queryKey: signalKeys.list(project, filter),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/projects/{project}/signals", {
          params: {
            path: { project },
            query: {
              limit: filter.limit,
              ...(filter.key ? { key: filter.key } : {}),
              ...(filter.tenant ? { tenant: filter.tenant } : {}),
              ...(filter.since ? { since: filter.since } : {}),
            },
          },
          signal,
        }),
      ),
  });

export function signalsHref(project: string, key: string | null = null, tenant: string | null = null): Route {
  const search = new URLSearchParams();
  if (key) search.set("key", key);
  if (tenant) search.set("tenant", tenant);
  const query = search.toString();
  return `/p/${encodeURIComponent(project)}/signals${query ? `?${query}` : ""}` as Route;
}
