"use client";

import { type ComponentType, createContext, type ReactNode, useContext } from "react";

import type { components } from "@/lib/api/schema";

/** A cron job card a hub message carries in a chat thread, and the chat it is in. */
export type CronMessageCardProps = { chatId: number; card: components["schemas"]["CronCard"] };

/** The compact trace of a chat run under its turn line: `active` while the run works. */
export type RunTraceProps = { project: string; runId: number; active: boolean };

type MessageCards = { cron: ComponentType<CronMessageCardProps> | null; trace: ComponentType<RunTraceProps> | null };

const MessageCardsContext = createContext<MessageCards>({ cron: null, trace: null });

/**
 * The cards of other features that a chat message draws under its text: the chats folder may not import another
 * feature folder, so the signed-in shell (`app/(app)/message-cards.tsx`) hands them in here. Without it a message
 * shows its text only, and a turn line no trace.
 */
export function MessageCardsProvider({ cards, children }: { cards: MessageCards; children: ReactNode }) {
  return <MessageCardsContext.Provider value={cards}>{children}</MessageCardsContext.Provider>;
}

export function useMessageCards(): MessageCards {
  return useContext(MessageCardsContext);
}
