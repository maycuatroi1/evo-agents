"use client";

import { useQueryClient } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { createContext, useContext, useEffect, useMemo, useRef } from "react";

import type { Feed } from "@/components/chats/feed-model";
import type { MessageSlot } from "@/components/chats/message-item";
import type { Chat } from "@/lib/chats";
import { askAnswer, askPlaces, exceptionPlaces, type WorkCard, workKeys } from "@/lib/work";

import { useChatDecisions } from "./use-chat-decisions";

const WorkAskCard = dynamic(() => import("@/components/chats/work-ask").then((module) => module.WorkAskCard), { ssr: false });
const WorkExceptionCard = dynamic(() => import("@/components/chats/work-ask").then((module) => module.WorkExceptionCard), { ssr: false });

export const WorkChatContext = createContext<{ chat: Pick<Chat, "id" | "agents" | "people">; card: WorkCard | null } | null>(null);

const REREAD_MS = 800;

export function useWorkUnder(feed: Feed, ended: boolean): MessageSlot {
  const decisionsUnder = useChatDecisions(feed, ended);
  const work = useContext(WorkChatContext);
  const queryClient = useQueryClient();
  const chatId = work?.chat.id ?? null;
  const seen = useRef(feed.lastSeq);
  useEffect(() => {
    if (chatId === null || feed.lastSeq === seen.current) return;
    seen.current = feed.lastSeq;
    const timer = setTimeout(() => void queryClient.invalidateQueries({ queryKey: workKeys.card(chatId) }), REREAD_MS);
    return () => clearTimeout(timer);
  }, [chatId, feed.lastSeq, queryClient]);

  const card = work?.card ?? null;
  const messages = useMemo(() => [...feed.entries.values()].map((entry) => entry.message), [feed.entries]);
  const places = useMemo(
    () => (card && chatId !== null ? { asks: askPlaces(card, chatId), exceptions: exceptionPlaces(card, messages) } : null),
    [card, chatId, messages],
  );
  return function workUnder(message) {
    const decisions = decisionsUnder(message);
    if (!places || !work || message.thread_root_id !== null) return decisions;
    const ask = places.asks.get(message.id);
    const exceptions = places.exceptions.get(message.id) ?? [];
    if (!ask && exceptions.length === 0) return decisions;
    return (
      <>
        {decisions}
        {ask ? <WorkAskCard ask={ask} answer={askAnswer(ask, messages)} chat={work.chat} /> : null}
        {exceptions.map((decision) => (
          <WorkExceptionCard key={decision.id} decision={decision} />
        ))}
      </>
    );
  };
}
