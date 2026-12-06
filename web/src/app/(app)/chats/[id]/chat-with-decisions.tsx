"use client";

import { useQuery } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { useTranslations } from "next-intl";

import { ChatView } from "@/components/chats/chat-view";
import { useMe } from "@/components/chats/hooks";
import { workHeadSlots } from "@/components/chats/work-head";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";
import { chatPageQuery } from "@/lib/chat-queries";
import { workCardQuery } from "@/lib/work";

import { AGENT_PANELS } from "./agent-panels";
import { useChatDecisions } from "./use-chat-decisions";
import { useWorkUnder, WorkChatContext } from "./use-work-under";

const WorkPinned = dynamic(() => import("@/components/chats/work-card").then((module) => module.WorkPinned), { ssr: false });
const WorkDecisionAnswer = dynamic(() => import("./work-decision").then((module) => module.WorkDecisionAnswer), { ssr: false });

export function ChatWithDecisions({ chatId, initialError }: { chatId: number; initialError: ApiErrorInfo | null }) {
  const t = useTranslations("chats.work");
  const me = useMe();
  // The page the chat reads: shared with ChatView, so this reads nothing more.
  const { data: page } = useQuery({ ...chatPageQuery(browserApi, chatId), enabled: false });
  const chat = page?.chat ?? null;
  const isWork = chat?.kind === "work";
  const work = useQuery({ ...workCardQuery(browserApi, chatId), enabled: isWork });
  if (!chat || !isWork) {
    return <ChatView key="chat" chatId={chatId} initialError={initialError} useUnder={useChatDecisions} agentPanels={AGENT_PANELS} />;
  }
  const card = work.data ?? null;
  const project = card?.system.project ?? null;
  const state = card
    ? ({ status: "success", card } as const)
    : work.error
      ? ({ status: "error", error: work.error.info, retry: () => void work.refetch() } as const)
      : ({ status: "pending" } as const);
  return (
    <WorkChatContext.Provider value={{ chat, card }}>
      <ChatView
        key="work"
        chatId={chatId}
        initialError={initialError}
        useUnder={useWorkUnder}
        agentPanels={AGENT_PANELS}
        headSlots={workHeadSlots(card)}
        slots={{
          pinned: (
            <WorkPinned
              state={state}
              chatId={chatId}
              me={me}
              answer={project ? (decision) => <WorkDecisionAnswer chatId={chatId} project={project} id={decision.id} /> : undefined}
            />
          ),
          placeholder: card?.coordinator ? t("placeholder", { coordinator: card.coordinator }) : t("placeholderAny"),
        }}
      />
    </WorkChatContext.Provider>
  );
}
