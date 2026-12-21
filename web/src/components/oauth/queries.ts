import { queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

export type ConsentView = components["schemas"]["ConsentView"];

export const consentKeys = {
  view: (request: string) => ["oauth", "consent", request] as const,
};

export const consentViewQuery = (api: ApiSource, request: string) =>
  queryOptions({
    queryKey: consentKeys.view(request),
    queryFn: ({ signal }) => call(api().GET("/v1/oauth/consent", { params: { query: { request } }, signal })),
    retry: false,
    staleTime: Infinity,
  });

export async function decideConsent(api: ApiClient, request: string, approve: boolean): Promise<string> {
  const answer = await call(
    api.POST("/v1/oauth/consent", { body: { request, approve }, headers: await csrfHeaders(api) }),
  );
  return answer.redirect_to;
}

export function clientDestination(target: string): string | null {
  try {
    const { protocol } = new URL(target);
    return protocol === "https:" || protocol === "http:" ? target : null;
  } catch {
    return null;
  }
}
