"use client";

import { type ComponentType, createContext, type ReactNode, useContext } from "react";

import type { components } from "@/lib/api/schema";

export type CronMessageCardProps = { chatId: number; card: components["schemas"]["CronCard"] };

export type RunTraceProps = { project: string; runId: number; active: boolean };

type MessageCards = { cron: ComponentType<CronMessageCardProps> | null; trace: ComponentType<RunTraceProps> | null };

const MessageCardsContext = createContext<MessageCards>({ cron: null, trace: null });

export function MessageCardsProvider({ cards, children }: { cards: MessageCards; children: ReactNode }) {
  return <MessageCardsContext.Provider value={cards}>{children}</MessageCardsContext.Provider>;
}

export function useMessageCards(): MessageCards {
  return useContext(MessageCardsContext);
}
