import { queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import { API_LOGIN_PATH } from "@/lib/config";
import { invitePath } from "@/lib/invite-path";
import type { ApiSource } from "@/lib/queries";

export type InvitePreview = components["schemas"]["InvitePreview"];
export type AcceptedInvite = components["schemas"]["InviteRow"];

export const inviteKeys = {
  all: ["invite"] as const,
  preview: (token: string) => ["invite", "preview", token] as const,
};

export const invitePreviewQuery = (api: ApiSource, token: string) =>
  queryOptions({
    queryKey: inviteKeys.preview(token),
    queryFn: ({ signal }) => call(api().POST("/v1/invites/preview", { body: { token }, signal })),
  });

export async function acceptInvite(api: ApiClient, token: string): Promise<AcceptedInvite> {
  return call(api.POST("/v1/invites/accept", { body: { token }, headers: await csrfHeaders(api) }));
}

export async function signOut(api: ApiClient): Promise<void> {
  await call(api.POST("/v1/auth/web/logout", { headers: await csrfHeaders(api) }));
}

export function signInHref(token: string): string {
  return `${API_LOGIN_PATH}?${new URLSearchParams({ next: invitePath(token) }).toString()}`;
}
