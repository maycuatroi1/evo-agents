import { queryOptions } from "@tanstack/react-query";
import type { Route } from "next";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

type Schemas = components["schemas"];
export type Secret = Schemas["Secret"];
export type SecretWrite = Schemas["SecretWrite"];
export type SecretWritten = Schemas["SecretWritten"];
export type SecretKind = Secret["kind"];

export const SECRET_KINDS = ["env", "git", "forge"] as const satisfies readonly SecretKind[];
export const SECRET_NAME = /^[a-z0-9][a-z0-9._-]{0,63}$/;
export const MAX_SECRET_NAME_CHARS = 64;
export { DENIED_ENV, DENIED_ENV_PREFIXES, ENV_NAME, MAX_ENV_VAR_CHARS } from "@/lib/secret-rules";
export const MAX_URL_PREFIX_CHARS = 2000;
export const MAX_USERNAME_CHARS = 200;
export const MAX_SECRET_BYTES = 16384;
export const MAX_SECRETS_PER_OWNER = 1000;
export const DEFAULT_GIT_USERNAME = "oauth2";

export const secretKeys = {
  all: ["secrets"] as const,
  list: ["secrets", "list"] as const,
};

export const secretsQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: secretKeys.list,
    queryFn: ({ signal }) => call(api().GET("/v1/secrets", { signal })),
  });

// Writes, each with the session's X-Evo-CSRF header.

export async function putSecret(api: ApiClient, name: string, body: SecretWrite): Promise<SecretWritten> {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/secrets/{name}", { params: { path: { name } }, body, headers }));
}

export async function deleteSecret(api: ApiClient, name: string): Promise<void> {
  const headers = await csrfHeaders(api);
  await call(api.DELETE("/v1/secrets/{name}", { params: { path: { name } }, headers }));
}

export const SECRETS_HREF = "/secrets" as Route;
