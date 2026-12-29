import { keepPreviousData, queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import { chatKeys } from "@/lib/chat-keys";
import type { Chat, ChatCandidate, ChatCreate, ChatEvents, ChatPage, GroupMessage } from "@/lib/chats";
import type { ApiSource } from "@/lib/queries";

export { chatComposeHref, chatKeys, chatQuery, chatsQuery, COMPOSE_PARAM, LIST_IDLE_MS, LIST_LIVE_MS, openDirectChat } from "@/lib/chat-keys";

export const PAGE_SIZE = 50;
export const THREAD_SIZE = 200;

export const chatPageQuery = (api: ApiSource, id: number) =>
  queryOptions({
    queryKey: chatKeys.page(id),
    queryFn: ({ signal }): Promise<ChatPage> =>
      call(api().GET("/v1/chats/{chat_id}/messages", { params: { path: { chat_id: id }, query: { limit: PAGE_SIZE } }, signal })),
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });

export const chatPeopleQuery = (api: ApiSource, agents: readonly string[]) => {
  const handles = [...new Set(agents)].sort();
  return queryOptions({
    queryKey: chatKeys.people(handles),
    queryFn: ({ signal }): Promise<ChatCandidate[]> => call(api().GET("/v1/chats/people", { params: { query: { agents: handles } }, signal })),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  });
};

export function olderMessages(api: ApiClient, id: number, before: number, signal?: AbortSignal): Promise<ChatPage> {
  return call(api.GET("/v1/chats/{chat_id}/messages", { params: { path: { chat_id: id }, query: { before, limit: PAGE_SIZE } }, signal }));
}

export function threadMessages(api: ApiClient, id: number, root: number, signal?: AbortSignal): Promise<ChatPage> {
  return call(api.GET("/v1/chats/{chat_id}/messages", { params: { path: { chat_id: id }, query: { thread: root, limit: THREAD_SIZE } }, signal }));
}

export function chatEventsAfter(api: ApiClient, id: number, after: number, signal?: AbortSignal): Promise<ChatEvents> {
  return call(api.GET("/v1/chats/{chat_id}/events", { params: { path: { chat_id: id }, query: { after, progress: true } }, signal }));
}

export function chatStreamPath(id: number, after: number): string {
  return `/v1/chats/${id}/stream?after=${after}&progress=true`;
}

export async function createChat(api: ApiClient, body: ChatCreate): Promise<Chat> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/chats", { body, headers }));
}

export async function setChatImage(api: ApiClient, id: number, data: string): Promise<Chat> {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/chats/{chat_id}/image", { params: { path: { chat_id: id } }, body: { data }, headers }));
}

export async function removeChatImage(api: ApiClient, id: number): Promise<Chat> {
  const headers = await csrfHeaders(api);
  return call(api.DELETE("/v1/chats/{chat_id}/image", { params: { path: { chat_id: id } }, headers }));
}

export async function setChatLabel(api: ApiClient, id: number, level: string): Promise<Chat> {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/chats/{chat_id}/label", { params: { path: { chat_id: id } }, body: { level }, headers }));
}

export async function removeChatLabel(api: ApiClient, id: number): Promise<Chat> {
  const headers = await csrfHeaders(api);
  return call(api.DELETE("/v1/chats/{chat_id}/label", { params: { path: { chat_id: id } }, headers }));
}

export async function sendChatMessage(api: ApiClient, id: number, body: string, replyTo: number | null, files: number[] = []): Promise<GroupMessage> {
  const headers = await csrfHeaders(api);
  const payload = { body, ...(replyTo ? { reply_to: replyTo } : {}), ...(files.length ? { attachment_ids: files } : {}) };
  return call(api.POST("/v1/chats/{chat_id}/messages", { params: { path: { chat_id: id } }, body: payload, headers }));
}

export async function sendAnswerPrompt(api: ApiClient, id: number, output: number, body: string): Promise<GroupMessage> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/chats/{chat_id}/messages", { params: { path: { chat_id: id } }, body: { body, from_answer: output }, headers }));
}

export async function retryChatTurn(api: ApiClient, id: number, run: number): Promise<{ run_id: number; of_run_id: number }> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/chats/{chat_id}/runs/{run_id}/retry", { params: { path: { chat_id: id, run_id: run } }, headers }));
}

export async function toggleReaction(api: ApiClient, id: number, message: number, emoji: string, on: boolean): Promise<GroupMessage> {
  const headers = await csrfHeaders(api);
  const path = { chat_id: id, message_id: message };
  if (on) return call(api.POST("/v1/chats/{chat_id}/messages/{message_id}/reactions", { params: { path }, body: { emoji }, headers }));
  return call(api.DELETE("/v1/chats/{chat_id}/messages/{message_id}/reactions", { params: { path, query: { emoji } }, headers }));
}

export async function markChatRead(api: ApiClient, id: number, seq: number): Promise<{ last_read_seq: number; unread: number }> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/chats/{chat_id}/read", { params: { path: { chat_id: id } }, body: { seq }, headers }));
}

export async function markAllChatsRead(api: ApiClient): Promise<{ chats: number }> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/chats/read", { headers }));
}

export async function addChatPerson(api: ApiClient, id: number, login: string): Promise<Chat> {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/chats/{chat_id}/people/{login}", { params: { path: { chat_id: id, login } }, headers }));
}

export async function removeChatPerson(api: ApiClient, id: number, login: string): Promise<void> {
  const headers = await csrfHeaders(api);
  await call(api.DELETE("/v1/chats/{chat_id}/people/{login}", { params: { path: { chat_id: id, login } }, headers }));
}

export async function addChatAgent(api: ApiClient, id: number, handle: string): Promise<Chat> {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/chats/{chat_id}/agents/{handle}", { params: { path: { chat_id: id, handle } }, headers }));
}

export async function removeChatAgent(api: ApiClient, id: number, handle: string): Promise<void> {
  const headers = await csrfHeaders(api);
  await call(api.DELETE("/v1/chats/{chat_id}/agents/{handle}", { params: { path: { chat_id: id, handle } }, headers }));
}

export type ThreadWait = components["schemas"]["ThreadWait"];
export const WAITS_LIVE_MS = 5_000;

export const threadWaitsQuery = (api: ApiSource, id: number, root: number) =>
  queryOptions({
    queryKey: chatKeys.waits(id, root),
    queryFn: ({ signal }): Promise<ThreadWait[]> =>
      call(api().GET("/v1/chats/{chat_id}/threads/{root_id}/waits", { params: { path: { chat_id: id, root_id: root } }, signal })).then((found) => found.waits),
    refetchInterval: (query) => (query.state.data?.some((wait) => wait.state === "waiting") ? WAITS_LIVE_MS : false),
  });
