"use client";

import { MessageSquareReply, Reply } from "lucide-react";
import dynamic from "next/dynamic";
import { useFormatter, useTranslations } from "next-intl";
import { type ReactNode, type Ref, useMemo } from "react";

import { DocButtons } from "@/components/data/doc-buttons";
import { SafeMarkdown } from "@/components/data/markdown";
import { OutputStrip } from "@/components/data/output-strip";
import { useMessageCards } from "@/components/message-cards";
import { linkedFiles } from "@/lib/attachments";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { type Chat, type ChatAuthor, type GroupMessage, isMine } from "@/lib/chats";
import { chatMentionMarks } from "@/lib/mention-marks";
import { isInteractiveAnswer } from "@/lib/outputs";
import { cn } from "@/lib/utils";

import { AgentMenu } from "./agent-menu";
import { messageDocs } from "./doc-model";
import { AuthorAvatar, NO_COLOUR } from "./faces";
import type { Quote } from "./line-model";
import { MessageHead, ReplyQuote, ThreadSummary } from "./message-parts";
import { MessageLinks, MessageRuns } from "./message-links";
import { MessageProgress } from "./message-progress";
import { ReactionChips, ReactionPicker } from "./reactions";
import { TurnEnd } from "./turn-line";
import { endedTurn } from "./turn-model";

export type MessageActions = {
  onReact: (message: GroupMessage, emoji: string, on: boolean) => void;
  onThread?: (root: number) => void;
  onReply?: (message: GroupMessage) => void;
  onQuote?: (quote: Quote) => void;
  reacting: number | null;
  under?: MessageSlot;
};

export type MessageSlot = (message: GroupMessage) => ReactNode;

type Props = MessageActions & {
  message: GroupMessage;
  chat: Pick<Chat, "agents" | "people">;
  me: string | null;
  thread?: { count: number; last: GroupMessage | null; authors: ChatAuthor[] } | null;
  runOn?: boolean;
  quote?: Quote | null;
  highlighted?: boolean;
  domId?: string;
  ref?: Ref<HTMLLIElement>;
};

const InteractiveAnswer = dynamic(() => import("./interactive-answer").then((module) => module.InteractiveAnswer), {
  ssr: false,
  loading: () => <Skeleton className="h-[322px] w-full rounded-lg" />,
});

const WorkRootCard = dynamic(() => import("./work-root-card").then((module) => module.WorkRootCard), { ssr: false });

export const READING_COLUMN = "mx-auto w-full max-w-4xl";

const COLUMN = {
  mine: "relative items-end max-w-[85%] md:max-w-[min(85%,calc(100%-5.5rem))]",
  theirs: "w-full items-start max-w-[calc(100%-2.5rem)]",
};
const ACTIONS = {
  mine: "md:top-0 md:right-full md:mr-1",
  theirs: "md:-top-3 md:right-1",
};

export function MessageItem(props: Props) {
  const { message, chat, me, thread, runOn = false, quote = null, highlighted = false, domId, onReact, onThread, onReply, onQuote, reacting, under, ref } = props;
  const t = useTranslations("chats.message");
  const tFiles = useTranslations("outputs.strip");
  const tAttach = useTranslations("attachments");
  const attached = linkedFiles(message.attachments, message.created_at);
  const outputs = message.outputs ?? [];
  const answers = outputs.filter(isInteractiveAnswer);
  const files = answers.length ? outputs.filter((output) => !isInteractiveAnswer(output)) : outputs;
  const format = useFormatter();
  const marks = useMemo(() => chatMentionMarks(chat), [chat]);
  const CronCard = useMessageCards().cron;
  const cron = message.cron && CronCard ? message.cron : null;
  const mine = isMine(message.author, me);
  const side = mine ? "mine" : "theirs";
  const busy = reacting === message.id;
  const toggle = (emoji: string, on: boolean) => onReact(message, emoji, on);
  const replies = thread?.count ?? 0;
  const id = domId ?? `message-${message.id}`;
  const reply = onReply
    ? { label: t("replyDirect"), icon: <Reply aria-hidden="true" />, act: () => onReply(message) }
    : onThread && thread !== undefined
      ? { label: t("reply"), icon: <MessageSquareReply aria-hidden="true" />, act: () => onThread(message.id) }
      : null;
  const projectOf = (handle: string) => chat.agents.find((agent) => agent.handle === handle)?.project ?? null;
  const ended = endedTurn(message);
  if (ended) {
    return (
      <li
        ref={ref}
        id={id}
        tabIndex={-1}
        aria-labelledby={`${id}-head`}
        data-testid="chat-message"
        data-message-id={message.id}
        data-author={message.author.kind}
        data-mine={false}
        data-run-on={runOn}
        data-highlighted={highlighted || undefined}
        className={cn(
          "flex gap-2 rounded-md px-2 pt-1.5 outline-none focus-visible:ring-2 focus-visible:ring-ring sm:px-3",
          highlighted && "ring-2 ring-brand",
        )}
      >
        <span className="w-8 shrink-0" aria-hidden="true" />
        <div id={`${id}-head`} className="min-w-0 flex-1">
          <TurnEnd turn={ended} project={projectOf(ended.handle)} chatId={message.chat_id} />
        </div>
      </li>
    );
  }
  return (
    <li
      ref={ref}
      id={id}
      tabIndex={-1}
      aria-labelledby={`${id}-head`}
      data-testid="chat-message"
      data-message-id={message.id}
      data-author={message.author.kind}
      data-mine={mine}
      data-run-on={runOn}
      data-highlighted={highlighted || undefined}
      className={cn(
        "group/message relative flex gap-2 rounded-md px-2 outline-none focus-visible:ring-2 focus-visible:ring-ring sm:px-3",
        mine && "justify-end",
        runOn ? "pt-0.5" : "pt-3",
      )}
    >
      {mine ? null : runOn ? <span className="w-8 shrink-0" aria-hidden="true" /> : <Face author={message.author} />}
      <div className={cn("flex min-w-0 flex-col gap-1", COLUMN[side], answers.length > 0 && "w-full")}>
        <MessageHead id={`${id}-head`} message={message} me={me} mine={mine} runOn={runOn} />
        {quote && onQuote ? <ReplyQuote quote={quote} me={me} marks={marks} onShow={onQuote} /> : null}
        {cron === null && (message.body || !attached.length) ? (
          <div
            className={cn(
              "max-w-full min-w-0 rounded-lg px-3 py-2 transition-shadow",
              mine ? "bg-brand-soft" : "bg-muted",
              !runOn && (mine ? "rounded-tr-xs" : "rounded-tl-xs"),
              highlighted && "ring-2 ring-brand",
            )}
            title={runOn ? format.dateTime(new Date(message.created_at), { dateStyle: "medium", timeStyle: "short" }) : undefined}
            data-testid="message-bubble"
          >
            <SafeMarkdown
              className="leading-6 [&_:not(pre)>code]:bg-card [&_p]:my-0 [&_p+p]:mt-2 [&_pre]:my-2 [&_pre]:bg-card"
              testId="message-body"
              mentions={marks}
            >
              {message.body}
            </SafeMarkdown>
          </div>
        ) : null}
        {answers.map((output) => (
          <InteractiveAnswer key={output.id} chatId={message.chat_id} output={output} />
        ))}
        <OutputStrip outputs={attached} label={tAttach("files")} className={cn(mine && "justify-end")} testId="message-attachments" />
        <OutputStrip outputs={files} label={tFiles("message")} className={cn(mine && "justify-end")} testId="message-files" />
        <DocButtons files={messageDocs(message)} className={cn(mine && "justify-end")} />
        <MessageLinks message={message} />
        <MessageProgress progress={message.progress} projectOf={projectOf} />
        {message.work ? <WorkRootCard work={message.work} /> : null}
        {cron && CronCard ? <CronCard chatId={message.chat_id} card={cron} /> : null}
        {under?.(message)}
        <div className={cn("flex flex-wrap items-center gap-1.5 md:contents", mine && "justify-end")}>
          <ReactionChips reactions={message.reactions} me={me} busy={busy} onToggle={toggle} />
          <div
            className={cn(
              "flex items-center gap-0.5",
              "md:pointer-events-none md:absolute md:z-10 md:rounded-sm md:border md:bg-popover md:p-0.5 md:opacity-0 md:shadow-popover md:transition-opacity",
              "md:group-focus-within/message:pointer-events-auto md:group-focus-within/message:opacity-100 md:group-hover/message:pointer-events-auto md:group-hover/message:opacity-100",
              "md:has-[[aria-expanded=true]]:pointer-events-auto md:has-[[aria-expanded=true]]:opacity-100",
              ACTIONS[side],
            )}
            data-testid="message-actions"
          >
            <ReactionPicker reactions={message.reactions} busy={busy} onToggle={toggle} />
            <MessageRuns message={message} chat={chat} />
            {reply ? (
              <Button type="button" variant="ghost" size="icon-sm" aria-label={reply.label} title={reply.label} onClick={reply.act} data-testid="message-reply">
                {reply.icon}
              </Button>
            ) : null}
          </div>
        </div>
        {thread && replies > 0 && onThread ? (
          <ThreadSummary root={message.id} count={replies} last={thread.last} authors={thread.authors} onOpen={onThread} />
        ) : null}
      </div>
    </li>
  );
}

function Face({ author }: { author: ChatAuthor }) {
  const face = <AuthorAvatar author={author} />;
  if (author.kind !== "agent" || !author.handle || !author.project) return <span className="mt-0.5 shrink-0">{face}</span>;
  const agent = { project: author.project, handle: author.handle, name: author.name, color: author.color ?? NO_COLOUR, icon_url: author.icon_url ?? null, deleted: author.deleted };
  return (
    <span className="mt-0.5 shrink-0 self-start">
      <AgentMenu agent={agent}>{face}</AgentMenu>
    </span>
  );
}
