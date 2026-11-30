"use client";

import dynamic from "next/dynamic";
import type { ReactNode } from "react";

import { MessageCardsProvider } from "@/components/message-cards";

/** The cron job card loads with the first message that carries one (`components/cron/message-card.tsx`). */
const CronMessageCard = dynamic(() => import("@/components/cron/message-card").then((module) => module.CronMessageCard), { ssr: false });

/** A chat run's compact trace loads once a turn line's Activity opens (`components/runs/chat-trace.tsx`). */
const ChatTrace = dynamic(() => import("@/components/runs/chat-trace").then((module) => module.ChatTrace), { ssr: false });

const CARDS = { cron: CronMessageCard, trace: ChatTrace };

/** The cards of other features a chat message draws (`components/message-cards.tsx`), for every page of the shell. */
export function MessageCards({ children }: { children: ReactNode }) {
  return <MessageCardsProvider cards={CARDS}>{children}</MessageCardsProvider>;
}
