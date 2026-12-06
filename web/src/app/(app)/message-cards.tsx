"use client";

import dynamic from "next/dynamic";
import type { ReactNode } from "react";

import { MessageCardsProvider } from "@/components/message-cards";

const CronMessageCard = dynamic(() => import("@/components/cron/message-card").then((module) => module.CronMessageCard), { ssr: false });

const ChatTrace = dynamic(() => import("@/components/runs/chat-trace").then((module) => module.ChatTrace), { ssr: false });

const CARDS = { cron: CronMessageCard, trace: ChatTrace };

export function MessageCards({ children }: { children: ReactNode }) {
  return <MessageCardsProvider cards={CARDS}>{children}</MessageCardsProvider>;
}
