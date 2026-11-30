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
  /** Put the visitor's emoji on the message, or take it off. */
  onReact: (message: GroupMessage, emoji: string, on: boolean) => void;
  /** Open the thread the message starts (a group chat). */
  onThread?: (root: number) => void;
  /** Answer the message from the chat's composer, in its thread (a direct chat): the agent's session goes on. */
  onReply?: (message: GroupMessage) => void;
  /** Show the message a reply quotes: in the line, or its thread when the page does not hold it. */
  onQuote?: (quote: Quote) => void;
  /** The message whose reaction the hub is writing now. */
  reacting: number | null;
  /** What the page puts under a message (the decisions its agent's run asked): the chat knows nothing of it. */
  under?: MessageSlot;
};

export type MessageSlot = (message: GroupMessage) => ReactNode;

type Props = MessageActions & {
  message: GroupMessage;
  chat: Pick<Chat, "agents" | "people">;
  me: string | null;
  /** The replies of the thread it starts, and the latest one held: what its summary says. Left out in a thread. */
  thread?: { count: number; last: GroupMessage | null; authors: ChatAuthor[] } | null;
  /** The message above is by the same author a moment before: no face and no name again. */
  runOn?: boolean;
  /** In a direct chat, what an answer answers when it does not sit right under it. */
  quote?: Quote | null;
  highlighted?: boolean;
  /** The element's id, unique in the page: the first message of a thread shows in the chat and in the thread. */
  domId?: string;
  ref?: Ref<HTMLLIElement>;
};

/** The side a message takes: the visitor's own on the right, anyone else's on the left after their face. */
/**
 * An interactive answer's frame and its bridge load with the first message that carries one; until then a box of the
 * frame's first height (320 px and its border) holds its place.
 */
const InteractiveAnswer = dynamic(() => import("./interactive-answer").then((module) => module.InteractiveAnswer), {
  ssr: false,
  loading: () => <Skeleton className="h-[322px] w-full rounded-lg" />,
});

/** The work card a hub message carries in a trace's root thread loads with the first such message (`work-root-card.tsx`). */
const WorkRootCard = dynamic(() => import("./work-root-card").then((module) => module.WorkRootCard), { ssr: false });

/**
 * The reading column of a chat's line and its composer (and of an expanded thread): centred in the view and at most
 * 56 rem wide, as ChatGPT and Claude.ai read, so a wide window gives its width to the text up to a readable line
 * instead of leaving a band empty beside it.
 */
export const READING_COLUMN = "mx-auto w-full max-w-4xl";

/**
 * A message's column in its row. Anyone else's fills the row after the face (its bubble as wide as its text needs,
 * its cards and decisions the column's width); the visitor's own leaves room on its open side for ACTIONS (three
 * small buttons, 98 px with their gap) from 768 px: less, and the actions of the widest message stick out of the log,
 * which then scrolls sideways.
 */
const COLUMN = {
  mine: "relative items-end max-w-[85%] md:max-w-[min(85%,calc(100%-5.5rem))]",
  theirs: "w-full items-start max-w-[calc(100%-2.5rem)]",
};
/**
 * React, the message's runs and Reply from 768 px, while it has the pointer or a key: beside the visitor's own bubble
 * at its top, on the side away from it; over the top right corner of anyone else's row, as Slack draws them, since
 * that message may fill the column.
 */
const ACTIONS = {
  mine: "md:top-0 md:right-full md:mr-1",
  theirs: "md:-top-3 md:right-1",
};

/**
 * One message of a chat as a chat app draws it (web/DESIGN.md, Chats): the visitor's own on the right in a `brand-soft`
 * bubble with no face; anyone else's on the left in a `muted` bubble after their face and name, shown once for messages
 * that run on. The text is Markdown that is never HTML, the chat's members it names marked without their `@`; under the bubble, its interactive answers in their
 * sandboxed frames (`interactive-answer.tsx`, the message then as wide as its column allows), the files of its run it carries (an agent's,
 * as chips that open the viewer, the bytes served to who reads the message), where it leads (its pull requests, a mention
 * the hub refused), how far each run it handed work to is (`message-progress.tsx`), the work card of a trace on the hub's
 * message that carries it (`work-root-card.tsx`) or the cron job card in place of its text (`message-cards.tsx`), what
 * the page puts under it, its reactions, and for a message that starts a thread, how many replies it has and a way
 * into it. In a direct chat a reply that does not sit right under what it answers quotes it above its bubble. React, its
 * runs (`MessageRuns`) and Reply sit beside it from 768 px, shown while the pointer is over it or a key is in it, and under it on phones.
 * The hub's message that an agent's run failed, was lost or was stopped is one compact line instead (`TurnEnd`).
 */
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
        {/* The reactions, then React, the runs and Reply: in the same row under 768 px; from 768 px those two sit beside the
            message at its top, shown while the pointer is over it, a key is in it or its picker is open. */}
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

/** The author's face before the message: an agent's opens its menu (`AgentMenu`), where the page has the agent sheet. */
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
