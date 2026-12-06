import { queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import { invitePath } from "@/lib/invite-path";
import type { ApiSource } from "@/lib/queries";

import { adminKeys, type Role } from "./data";

export type InviteRow = components["schemas"]["InviteRow"];
export type InviteCreated = components["schemas"]["InviteCreated"];
export type InviteKind = InviteRow["kind"];
export const INVITE_KINDS: readonly InviteKind[] = ["join", "register"];

export const INVITE_DAYS = { min: 1, max: 30, initial: 7 } as const;

export const invitesKey = [...adminKeys.all, "invites"] as const;

export const adminInvitesQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: invitesKey,
    queryFn: ({ signal }) => call(api().GET("/v1/admin/invites", { signal })),
  });

export type InviteInput = {
  kind: InviteKind;
  project: string;
  role: Role;
  maxLevel: string;
  forLogin: string;
  days: number;
};

export async function createInvite(api: ApiClient, input: InviteInput): Promise<InviteCreated> {
  const headers = await csrfHeaders(api);
  const forLogin = input.forLogin.trim() || null;
  const body =
    input.kind === "join"
      ? { kind: input.kind, project: input.project, role: input.role, max_level: input.maxLevel, for_login: forLogin, days: input.days }
      : { kind: input.kind, for_login: forLogin, days: input.days };
  return call(api.POST("/v1/admin/invites", { body, headers }));
}

export async function revokeInvite(api: ApiClient, id: number): Promise<InviteRow> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/admin/invites/{invite_id}/revoke", { params: { path: { invite_id: id } }, headers }));
}

export function inviteLink(created: Pick<InviteCreated, "url" | "token">, origin: string): string {
  return created.url ?? `${origin}${invitePath(created.token)}`;
}

export function revocable(row: Pick<InviteRow, "status" | "kind" | "used_at">): boolean {
  return row.status === "open" || (row.kind === "register" && row.status === "accepted" && row.used_at === null);
}

export function validDays(value: string): boolean {
  const days = Number(value);
  return /^\d+$/.test(value.trim()) && days >= INVITE_DAYS.min && days <= INVITE_DAYS.max;
}
