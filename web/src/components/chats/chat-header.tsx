"use client";

import { ArrowLeft, Bot, FolderKanban, Info, Users } from "lucide-react";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";
import { createContext, type ReactNode, useContext, useState } from "react";

import { AgentAvatar } from "@/components/data/agent-avatar";
import { NAME_LINK, Tag } from "@/components/data/identifier";
import { VisibilityTag } from "@/components/data/visibility";
import { InlineError, type WriteFailure } from "@/components/feedback/notice";
import { PageHeader } from "@/components/shell/page-header";
import { Button } from "@/components/ui/button";
import { agentHref } from "@/lib/agent-queries";
import { agentAuthor, type Chat, type ChatAgent, chatsHref } from "@/lib/chats";

import { AgentMenu } from "./agent-menu";
import { ChatAvatar } from "./chat-avatar";
import { ChatImageControl } from "./chat-image-control";
import { ChatLabelControl } from "./chat-label-control";

export type ChatHeadSlots = { title?: (name: ReactNode) => ReactNode; actions?: ReactNode; heading?: string; tags?: ReactNode; sub?: ReactNode };

function levelsOf(chat: Pick<Chat, "label">): string[] {
  const levels = chat.label.map((label) => (typeof label.level === "string" ? label.level : null)).filter((level): level is string => level !== null);
  return [...new Set(levels)];
}

export const ChatBackContext = createContext<{ label: string; onBack: () => void } | null>(null);

function BackLink() {
  const t = useTranslations("chats.header");
  const framed = useContext(ChatBackContext);
  if (framed) {
    return (
      <Button type="button" variant="ghost" size="icon-sm" className="-ml-1 max-md:size-11 md:hidden" aria-label={framed.label} onClick={framed.onBack} data-testid="home-back">
        <ArrowLeft aria-hidden="true" />
      </Button>
    );
  }
  return (
    <Button asChild variant="ghost" size="icon-sm" className="-ml-1 lg:hidden">
      <Link href={chatsHref()} aria-label={t("back")} data-testid="chat-back">
        <ArrowLeft aria-hidden="true" />
      </Link>
    </Button>
  );
}

export function ChatHeader({ chat, me, onMembers, slots }: { chat: Chat; me: string | null; onMembers: () => void; slots?: ChatHeadSlots }) {
  const [problem, setProblem] = useState<WriteFailure | null>(null);
  const agent = chat.kind === "direct" ? (chat.agents[0] ?? null) : null;
  return (
    <div className="flex flex-col gap-2 border-b px-3 py-2 sm:px-4" data-testid="chat-head" data-kind={chat.kind}>
      {agent ? (
        <DirectHead chat={chat} agent={agent} onDetails={onMembers} slots={slots} />
      ) : (
        <GroupHead
          chat={chat}
          me={me}
          onMembers={onMembers}
          slots={slots}
          image={<ChatImageControl chat={chat} me={me} onProblem={setProblem} />}
          label={<ChatLabelControl chat={chat} onProblem={setProblem} />}
        />
      )}
      {problem ? (
        <div data-testid="chat-image-problem">
          <InlineError text={problem.text} detail={problem.detail} requestId={problem.requestId} />
        </div>
      ) : null}
    </div>
  );
}

function GroupHead({ chat, me, onMembers, slots, image, label }: { chat: Chat; me: string | null; onMembers: () => void; slots?: ChatHeadSlots; image: ReactNode; label: ReactNode }) {
  const t = useTranslations("chats.header");
  const format = useFormatter();
  const agents = chat.agents.filter((agent) => !agent.deleted);
  const names = [...agents.map((agent) => agent.name || agent.handle), ...chat.people.filter((person) => person.login.toLowerCase() !== me?.toLowerCase()).map((person) => person.login)];
  const shown = names.slice(0, 4);
  const who = names.length > shown.length ? t("andMore", { names: shown.join(", "), count: names.length - shown.length }) : names.length ? format.list(shown, { type: "conjunction" }) : t("onlyYou");
  return (
    <PageHeader
      className="min-w-0"
      leading={
        <>
          <BackLink />
          {image}
        </>
      }
      title={<span id="chat-title" data-testid="chat-title">{slots?.heading ?? chat.title}</span>}
      status={slots?.tags}
      tags={levelsOf(chat).map((level) => (
        <VisibilityTag key={level} level={level} testId="chat-visibility" />
      ))}
      actions={
        <>
          {agents.length ? (
            <span className="hidden -space-x-1.5 sm:flex" data-testid="chat-head-agents">
              {agents.slice(0, 4).map((agent) => (
                <AgentMenu key={`${agent.project}/${agent.handle}`} agent={agent} align="end">
                  <AgentAvatar agent={agent} size="sm" className="ring-2 ring-card" />
                </AgentMenu>
              ))}
            </span>
          ) : null}
          {label}
          <Button type="button" variant="outline" size="sm" onClick={onMembers} data-testid="chat-members-open">
            <Users aria-hidden="true" />
            <span className="tabular-nums">{t("members", { count: chat.people.length + chat.agents.length })}</span>
          </Button>
        </>
      }
      sub={
        <span className="inline-flex max-w-full flex-wrap items-center gap-x-3 gap-y-1">
          {slots?.sub}
          <span data-testid="chat-who">{who}</span>
        </span>
      }
      testId="chat-header"
    />
  );
}

function DirectHead({ chat, agent, onDetails, slots }: { chat: Chat; agent: ChatAgent; onDetails: () => void; slots?: ChatHeadSlots }) {
  const t = useTranslations("chats.header");
  const name = (
    <span id="chat-title" data-testid="chat-title">
      {agent.name}
    </span>
  );
  return (
    <header className="flex min-w-0 items-start gap-2 md:gap-3" data-testid="chat-header">
      <div className="flex min-h-11 shrink-0 items-center gap-2 md:min-h-10 md:gap-3 lg:min-h-9">
        <BackLink />
        <AgentMenu agent={agent}>
          <ChatAvatar face={{ kind: "agent", agent: agentAuthor(agent) }} />
        </AgentMenu>
      </div>
      <div className="flex min-w-0 flex-1 flex-col gap-0.5 lg:flex-row lg:items-center lg:gap-3">
        <div className="flex min-h-11 min-w-0 items-center gap-2 md:min-h-10 lg:min-h-9 lg:max-w-[60%]">
          <h1 className="min-w-0 truncate text-lg font-semibold tracking-tight" title={agent.name}>
            {slots?.title ? (
              slots.title(name)
            ) : (
              <AgentMenu agent={agent} shape="text" testId="agent-menu-name">
                {name}
              </AgentMenu>
            )}
          </h1>
          <Tag data-testid="chat-direct-tag">
            <Bot aria-hidden="true" />
            <span className="max-md:sr-only">{t("direct")}</span>
          </Tag>
          {agent.deleted ? <Tag className="text-danger">{t("deleted")}</Tag> : null}
        </div>
        <p className="text-[13px] leading-[18px] text-muted-foreground [overflow-wrap:anywhere] lg:min-w-0 lg:flex-1 lg:overflow-hidden" data-slot="page-sub">
          <span className="inline-flex max-w-full flex-wrap items-center gap-x-3 gap-y-1 lg:flex-nowrap" data-testid="chat-who">
            <Link href={agentHref(agent.project, agent.handle)} className={`${NAME_LINK} max-w-full truncate font-mono text-[13px] font-normal`} title={t("agentPage", { name: agent.name })} data-testid="chat-agent-link">
              {agent.handle}
            </Link>
            <span className="inline-flex min-w-0 items-center gap-1" data-testid="chat-agent-project">
              <FolderKanban className="size-3.5 shrink-0" aria-hidden="true" />
              <span className="sr-only">{t("project")}</span>
              <span className="truncate">{agent.project}</span>
            </span>
            {levelsOf(chat).map((level) => (
              <VisibilityTag key={level} level={level} testId="chat-visibility" />
            ))}
          </span>
        </p>
      </div>
      <div className="flex h-11 shrink-0 items-center gap-2 md:h-10 lg:h-9">
        {slots?.actions ? <div className="flex items-center gap-2 max-md:hidden">{slots.actions}</div> : null}
        <Button type="button" variant="outline" size="sm" onClick={onDetails} className="max-md:min-w-11" data-testid="chat-details-open">
          <Info aria-hidden="true" />
          <span className="max-md:sr-only">{t("details")}</span>
        </Button>
      </div>
    </header>
  );
}
