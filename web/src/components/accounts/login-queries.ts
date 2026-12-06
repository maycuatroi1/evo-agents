import { queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

import { accountKeys } from "./queries";

type Schemas = components["schemas"];
export type SecretWrite = Schemas["SecretWrite"];
export type SecretWritten = Schemas["SecretWritten"];
export type SecretSummary = Pick<Schemas["Secret"], "name" | "kind" | "env_var">;

export const SECRET_NAME = /^[a-z0-9][a-z0-9._-]{0,63}$/;
export const MAX_SECRET_NAME_CHARS = 64;
export const MAX_SECRET_BYTES = 16384;

export const SECRETS_PAGE_KEY = ["secrets"] as const;

export const secretNamesQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: accountKeys.secrets,
    queryFn: async ({ signal }): Promise<SecretSummary[]> => {
      const secrets = await call(api().GET("/v1/secrets", { signal }));
      return secrets.map(({ name, kind, env_var }) => ({ name, kind, env_var }));
    },
  });

export const workersQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: accountKeys.workers,
    queryFn: ({ signal }) => call(api().GET("/v1/workers", { signal })),
  });

export const poolsQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: accountKeys.pools,
    queryFn: ({ signal }) => call(api().GET("/v1/worker-pools", { signal })),
  });

// The write, with the session's X-Evo-CSRF header.

export async function putAccountToken(api: ApiClient, name: string, body: SecretWrite): Promise<SecretWritten> {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/secrets/{name}", { params: { path: { name } }, body, headers }));
}
