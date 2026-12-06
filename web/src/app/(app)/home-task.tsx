"use client";

import { useQuery } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { useTranslations } from "next-intl";

import { type ChatLineProps, ChatView } from "@/components/chats/chat-view";
import { browserApi } from "@/lib/api/browser";
import { chatPageQuery } from "@/lib/chat-queries";
import { workCardQuery } from "@/lib/work";

import { AGENT_PANELS } from "./chats/[id]/agent-panels";
import { ChatWithDecisions } from "./chats/[id]/chat-with-decisions";
import { useWorkUnder, WorkChatContext } from "./chats/[id]/use-work-under";

const TaskLine = dynamic(() => import("@/components/chats/task-view").then((module) => module.TaskLine), { ssr: false });
const WorkPinned = dynamic(() => import("@/components/chats/work-card").then((module) => module.WorkPinned), { ssr: false });
const WorkDecisionAnswer = dynamic(() => import("./chats/[id]/work-decision").then((module) => module.WorkDecisionAnswer), { ssr: false });

export function HomeTask({ chatId }: { chatId: number }) {
  const t = useTranslations("chats.work");
  // The page the chat reads: shared with ChatView, so this reads nothing more.
  const { data: page } = useQuery({ ...chatPageQuery(browserApi, chatId), enabled: false });
  const chat = page?.chat ?? null;
  const isWork = chat?.kind === "work";
  const work = useQuery({ ...workCardQuery(browserApi, chatId), enabled: isWork });
  if (!chat || !isWork) return <ChatWithDecisions key="chat" chatId={chatId} initialError={null} />;
  const card = work.data ?? null;
  return (
    <WorkChatContext.Provider value={{ chat, card }}>
      <ChatView
        key="task"
        chatId={chatId}
        initialError={null}
        useUnder={useWorkUnder}
        agentPanels={AGENT_PANELS}
        slots={{
          line: HomeTaskLine,
          placeholder: card?.coordinator ? t("placeholder", { coordinator: card.coordinator }) : t("placeholderAny"),
        }}
      />
    </WorkChatContext.Provider>
  );
}

function HomeTaskLine(props: ChatLineProps) {
  const chatId = props.chat.id;
  // The card HomeTask reads: shared, so this reads nothing more.
  const work = useQuery(workCardQuery(browserApi, chatId));
  const card = work.data ?? null;
  const project = card?.system.project ?? null;
  if (!card) {
    return (
      <WorkPinned
        state={work.error ? { status: "error", error: work.error.info, retry: () => void work.refetch() } : { status: "pending" }}
        chatId={chatId}
        me={props.me}
      />
    );
  }
  return <TaskLine card={card} answer={project ? (decision) => <WorkDecisionAnswer chatId={chatId} project={project} id={decision.id} /> : undefined} {...props} />;
}
