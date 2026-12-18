import { queryOptions } from "@tanstack/react-query";

import { call } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

type Schemas = components["schemas"];
export type Secret = Schemas["Secret"];
export type Notification = Schemas["Notification"];

const ITEMS_LIMIT = 200;

export const ownSecretsQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: ["secrets", "list"] as const,
    queryFn: ({ signal }) => call(api().GET("/v1/secrets", { signal })),
  });

export const credentialItemsQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: ["me", "notifications", "credential-items"] as const,
    queryFn: ({ signal }) => call(api().GET("/v1/me/notifications", { params: { query: { kind: "item", limit: ITEMS_LIMIT } }, signal })),
    refetchInterval: 60_000,
  });
