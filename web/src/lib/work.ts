import { queryOptions } from "@tanstack/react-query";
import type { Route } from "next";

import { call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

type Schemas = components["schemas"];
export type WorkCard = Schemas["WorkCard"];
export type WorkBrief = Schemas["WorkBrief"];
export type WorkAsk = Schemas["WorkAsk"];
export type WorkDecision = Schemas["WorkDecision"];
export type WorkWaiting = Schemas["WorkWaiting"];
export type WorkStatus = WorkBrief["status"];

type Summary = Schemas["ChatSummary"];
type Message = Schemas["GroupMessage"];

export const workKeys = {
  card: (chatId: number) => ["chats", "work", chatId] as const,
};

export const WORK_LIVE_MS = 15_000;

export const workCardQuery = (api: ApiSource, chatId: number) =>
  queryOptions({
    queryKey: workKeys.card(chatId),
    queryFn: ({ signal }): Promise<WorkCard> => call(api().GET("/v1/chats/{chat_id}/work", { params: { path: { chat_id: chatId } }, signal })),
    refetchInterval: (query) => (query.state.data?.status === "done" || query.state.error ? false : WORK_LIVE_MS),
  });

export function observeHref(system: WorkBrief["system"]): Route | null {
  if (system.id === null || !system.project) return null;
  return `/p/${encodeURIComponent(system.project)}/systems/${encodeURIComponent(system.slug)}?mode=observe` as Route;
}

export type WorkGroup = {
  key: string;
  name: string;
  open: Summary[];
  done: Summary[];
};

export function groupWorkChats(chats: readonly Summary[]): { others: Summary[]; groups: WorkGroup[] } {
  const others: Summary[] = [];
  const groups = new Map<string, WorkGroup>();
  for (const chat of chats) {
    const work = chat.work;
    if (!work) {
      others.push(chat);
      continue;
    }
    const key = `${work.system.project ?? ""}/${work.system.slug}`;
    let group = groups.get(key);
    if (!group) {
      group = { key, name: work.system.name ?? work.system.slug, open: [], done: [] };
      groups.set(key, group);
    }
    (work.status === "done" ? group.done : group.open).push(chat);
  }
  return { others, groups: [...groups.values()] };
}

export function answerable(decision: WorkDecision, me: string | null): boolean {
  return decision.kind === "person" && decision.state === "open" && me !== null && decision.asked_of?.toLowerCase() === me.toLowerCase();
}

export function askPlaces(card: Pick<WorkCard, "asks">, chatId: number): Map<number, WorkAsk> {
  const places = new Map<number, WorkAsk>();
  for (const ask of card.asks) {
    if (ask.thread && ask.thread.chat_id === chatId && !places.has(ask.thread.root_id)) places.set(ask.thread.root_id, ask);
  }
  return places;
}

export function exceptionPlaces(card: Pick<WorkCard, "decisions">, messages: Iterable<Message>): Map<number, WorkDecision[]> {
  const byRun = new Map<number, Message>();
  for (const message of messages) {
    if (message.run_id === null) continue;
    const held = byRun.get(message.run_id);
    if (!held || message.seq < held.seq) byRun.set(message.run_id, message);
  }
  const places = new Map<number, WorkDecision[]>();
  for (const decision of card.decisions) {
    if (decision.kind !== "orchestrator" || decision.run_id === null) continue;
    const message = byRun.get(decision.run_id);
    if (!message) continue;
    const root = message.thread_root_id ?? message.id;
    places.set(root, [...(places.get(root) ?? []), decision]);
  }
  return places;
}

export function askAnswer(ask: Pick<WorkAsk, "agent" | "thread">, messages: Iterable<Message>): Message | null {
  if (!ask.thread || !ask.agent) return null;
  let last: Message | null = null;
  for (const message of messages) {
    if (message.thread_root_id !== ask.thread.root_id || message.author.kind !== "agent" || message.author.handle !== ask.agent) continue;
    if (!last || message.seq > last.seq) last = message;
  }
  return last;
}

export function threadHref(thread: NonNullable<WorkAsk["thread"]>): Route {
  return `/chats/${thread.chat_id}?thread=${thread.root_id}` as Route;
}

export async function markHandled(api: ApiSource, chatId: number): Promise<WorkCard> {
  const client = api();
  const headers = await csrfHeaders(client);
  return call(client.POST("/v1/chats/{chat_id}/work/handled", { params: { path: { chat_id: chatId } }, headers }));
}
