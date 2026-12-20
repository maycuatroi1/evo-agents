import { queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { ApiSource } from "@/lib/queries";

import type { CredentialShare, ShareWrite } from "./model";

export const shareKeys = { chart: ["org", "chart"] as const };

export const shareChartQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: shareKeys.chart,
    queryFn: ({ signal }) => call(api().GET("/v1/org", { signal })),
    staleTime: 60_000,
  });

export async function createShare(api: ApiClient, name: string, body: ShareWrite): Promise<CredentialShare> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/secrets/{name}/shares", { params: { path: { name } }, body, headers }));
}

export async function revokeShare(api: ApiClient, id: number): Promise<CredentialShare> {
  const headers = await csrfHeaders(api);
  return call(api.DELETE("/v1/shares/{share_id}", { params: { path: { share_id: id } }, headers }));
}

export async function extendShare(api: ApiClient, id: number, expiresAt: string | null): Promise<CredentialShare> {
  const headers = await csrfHeaders(api);
  return call(api.PATCH("/v1/shares/{share_id}", { params: { path: { share_id: id } }, body: { expires_at: expiresAt }, headers }));
}
