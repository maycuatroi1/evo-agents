import { queryOptions } from "@tanstack/react-query";
import type { Route } from "next";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

type Chat = components["schemas"]["Chat"];
type ChatSummary = components["schemas"]["ChatSummary"];
export type ChatHomeAgent = components["schemas"]["ChatHomeAgent"];

export const chatKeys = {
  all: ["chats"] as const,
  list: ["chats", "list"] as const,
  one: (id: number) => ["chats", "one", id] as const,
  page: (id: number) => ["chats", "one", id, "page"] as const,
  waits: (id: number, root: number) => ["chats", "one", id, "waits", root] as const,
  people: (agents: readonly string[]) => ["chats", "people", ...agents] as const,
  agents: ["chats", "home-agents"] as const,
};

export const LIST_LIVE_MS = 10_000;
export const LIST_IDLE_MS = 30_000;
export const chatsQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: chatKeys.list,
    queryFn: ({ signal }): Promise<ChatSummary[]> => call(api().GET("/v1/chats", { signal })),
  });

export const chatAgentsQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: chatKeys.agents,
    queryFn: ({ signal }): Promise<ChatHomeAgent[]> => call(api().GET("/v1/me/chat-agents", { signal })),
  });

export const chatQuery = (api: ApiSource, id: number) =>
  queryOptions({
    queryKey: chatKeys.one(id),
    queryFn: ({ signal }): Promise<Chat> => call(api().GET("/v1/chats/{chat_id}", { params: { path: { chat_id: id } }, signal })),
  });


export function chatsHref(): Route {
  return "/chats" as Route;
}

export function chatHref(id: number, message?: number | null): Route {
  return (message ? `/chats/${id}?message=${message}` : `/chats/${id}`) as Route;
}

export const COMPOSE_PARAM = "compose";

export function chatComposeHref(id: number): Route {
  return `/chats/${id}?${COMPOSE_PARAM}=1` as Route;
}

export async function openDirectChat(api: ApiClient, handle: string): Promise<Chat> {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/chats/direct/{handle}", { params: { path: { handle } }, headers }));
}
