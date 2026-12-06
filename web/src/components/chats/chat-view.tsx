"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleSlash } from "lucide-react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useTranslations } from "next-intl";
import { type ComponentType, type ReactNode, useCallback, useEffect, useRef, useState } from "react";

import { FileDropFrame } from "@/components/data/attachments";
import { OpenDocContext } from "@/components/data/doc-buttons";
import { InFrame } from "@/components/data/data-card";
import { notifyFailure } from "@/components/feedback/toast";
import { useLiveSignal } from "@/components/live/live-context";
import { QueryView, useHubQuery } from "@/components/states/query-view";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetTitle } from "@/components/ui/sheet";
import { useMediaQuery } from "@/hooks/use-media-query";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";
import { chatKeys, chatPageQuery, chatQuery, COMPOSE_PARAM, toggleReaction } from "@/lib/chat-queries";
import { type Chat, type ChatPage, chatsHref, type ChatSummary, type GroupMessage } from "@/lib/chats";
import { chatMentionMarks, plainMentions } from "@/lib/mention-marks";
import { cn } from "@/lib/utils";

import { AgentActionsContext, type AgentTab, type AgentTarget } from "./agent-menu";
import type { AgentPanels } from "./agent-sheet";
import { ChatComposer } from "./composer";
import { type ChatHeadSlots, ChatHeader } from "./chat-header";
import { CARD, ChatLoading } from "./chat-loading";
import { ChatDocPanel } from "./doc-panel";
import type { Feed } from "./feed-model";
import { useChatFailure, useMe } from "./hooks";
import { preview, type Quote } from "./line-model";
import { type MessageActions, type MessageSlot, READING_COLUMN } from "./message-item";
import { MessageList } from "./message-list";
import { OpenThreadContext } from "./open-thread";
import { useAuthorLabel } from "./message-parts";
import { ThreadPanel } from "./thread-panel";
import { ThreadResizeHandle, useThreadWidth } from "./thread-width";
import { useChatFeed } from "./use-chat-feed";

const MembersSheet = dynamic(() => import("./members-sheet").then((module) => module.MembersSheet), { ssr: false });
const AgentSheet = dynamic(() => import("./agent-sheet").then((module) => module.AgentSheet), { ssr: false });

const THREAD_COLUMN_QUERY = "(min-width: 80rem)";
const DOC_COLUMN_QUERY = "(min-width: 64rem)";

export type UseUnder = (feed: Feed, ended: boolean) => MessageSlot | undefined;
const useNothingUnder: UseUnder = () => undefined;
export type ChatLineProps = Pick<MessageActions, "onReact" | "onThread" | "reacting" | "under"> & {
  chat: Chat;
  me: string | null;
  feed: Feed;
  highlight: number | null;
  loadOlder: () => Promise<void>;
  loadThread: (root: number) => Promise<void>;
  onDetails: () => void;
};
export type ChatSlots = { pinned?: ReactNode; placeholder?: string; line?: ComponentType<ChatLineProps> };

export function ChatView({
  chatId,
  initialError,
  useUnder = useNothingUnder,
  agentPanels,
  headSlots,
  slots,
}: {
  chatId: number;
  initialError: ApiErrorInfo | null;
  useUnder?: UseUnder;
  agentPanels?: AgentPanels;
  headSlots?: ChatHeadSlots;
  slots?: ChatSlots;
}) {
  const state = useHubQuery(chatPageQuery(browserApi, chatId), initialError);
  return (
    <QueryView state={state} loading={<ChatLoading />}>
      {(page) => <Conversation key={chatId} page={page} useUnder={useUnder} agentPanels={agentPanels} headSlots={headSlots} slots={slots} />}
    </QueryView>
  );
}

function urlWith(params: Record<string, string | null>) {
  const url = new URL(window.location.href);
  for (const [key, value] of Object.entries(params)) {
    if (value === null) url.searchParams.delete(key);
    else url.searchParams.set(key, value);
  }
  window.history.replaceState(window.history.state, "", url);
}

function numberParam(value: string | null): number | null {
  return value && /^[1-9][0-9]{0,17}$/.test(value) ? Number(value) : null;
}

function Conversation({ page, useUnder, agentPanels, headSlots, slots }: { page: ChatPage; useUnder: UseUnder; agentPanels?: AgentPanels; headSlots?: ChatHeadSlots; slots?: ChatSlots }) {
  const t = useTranslations("chats.view");
  const tDoc = useTranslations("chats.doc");
  const queryClient = useQueryClient();
  const params = useSearchParams();
  const me = useMe();
  const failure = useChatFailure();
  const chatId = page.chat.id;
  const { data: chat = page.chat } = useQuery({ ...chatQuery(browserApi, chatId), initialData: page.chat, staleTime: 30_000 });
  const onMembers = useCallback(() => void queryClient.invalidateQueries({ queryKey: chatKeys.one(chatId) }), [queryClient, chatId]);
  // Another member changed the chat's image: the head shows it now, and the list once it reads the chats again.
  const onImage = useCallback(
    (imageUrl: string | null) => {
      queryClient.setQueryData<Chat>(chatKeys.one(chatId), (held) => (held ? { ...held, image_url: imageUrl } : held));
      queryClient.setQueryData<ChatSummary[]>(chatKeys.list, (list) => list?.map((item) => (item.id === chatId ? { ...item, image_url: imageUrl } : item)));
    },
    [queryClient, chatId],
  );
  const live = useChatFeed({ chatId, page, me, onMembers, onImage });

  // Opened to write (an agent's avatar or its Chat button): the composer takes the focus, and the address drops it.
  const compose = params.get(COMPOSE_PARAM);
  useEffect(() => {
    if (compose !== null) urlWith({ [COMPOSE_PARAM]: null });
  }, [compose]);
  useLiveSignal(live.signal);

  const wide = useMediaQuery(THREAD_COLUMN_QUERY);
  const [thread, setThread] = useState<number | null>(() => numberParam(params.get("thread")));
  const [highlight, setHighlight] = useState<number | null>(() => numberParam(params.get("message")));
  const [members, setMembers] = useState(false);
  const [agentSheet, setAgentSheet] = useState<{ agent: AgentTarget; tab: AgentTab } | null>(null);
  const openAgent = useCallback(
    (agent: AgentTarget, tab: AgentTab) => {
      const known = chat.agents.find((each) => each.handle === agent.handle && each.project === agent.project);
      setMembers(false);
      setAgentSheet({ agent: known ? { ...agent, is_default: known.is_default } : agent, tab });
    },
    [chat.agents],
  );
  const opener = useRef<HTMLElement | null>(null);
  // The thread's place: a column the visitor widens or narrows beside the chat, or the whole view to work in it.
  const frame = useRef<HTMLDivElement | null>(null);
  const threadWidth = useThreadWidth();
  const [threadFull, setThreadFull] = useState(false);
  const [doc, setDoc] = useState<string | null>(null);
  const docWide = useMediaQuery(DOC_COLUMN_QUERY);
  const docOpener = useRef<HTMLElement | null>(null);
  const openDoc = useCallback((name: string) => {
    docOpener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setDoc(name);
  }, []);
  const closeDoc = () => {
    setDoc(null);
    docOpener.current?.focus();
  };

  const { locate } = live;
  const linked = useRef(highlight);
  useEffect(() => {
    const id = linked.current;
    if (id === null) return;
    linked.current = null;
    const oldest = page.messages[0]?.seq ?? null;
    void locate(id).then((message) => {
      if (!message) return setHighlight(null);
      const older = oldest !== null && message.seq < oldest;
      const root = page.chat.kind === "direct" ? (older ? (message.thread_root_id ?? message.id) : null) : (message.thread_root_id ?? (older ? message.id : null));
      if (root !== null) setThread(root);
    });
  }, [locate, page]);

  const openThread = (root: number) => {
    opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setThread(root);
    urlWith({ thread: String(root), message: null });
  };
  const closeThread = () => {
    setThread(null);
    setThreadFull(false);
    setHighlight(null);
    urlWith({ thread: null, message: null });
    opener.current?.focus();
  };

  // A direct chat's Reply: the composer answers that message, in its thread, and takes the focus each time.
  const authorLabel = useAuthorLabel();
  const [replying, setReplying] = useState<GroupMessage | null>(null);
  const [replyFocus, setReplyFocus] = useState(0);
  const replyTo = (message: GroupMessage) => {
    setReplying(message);
    setReplyFocus((count) => count + 1);
  };
  // A quote shows the message it names where it sits in the line, marked; one older than the page, in its thread.
  const showQuote = (quote: Quote) => {
    const target = quote.message;
    const element = target ? document.getElementById(`message-${target.id}`) : null;
    if (!target || !element) return openThread(quote.root);
    setHighlight(target.id);
    element.scrollIntoView({ block: "center" });
    element.focus({ preventScroll: true });
  };

  const [reacting, setReacting] = useState<number | null>(null);
  const react = useMutation({
    mutationFn: ({ message, emoji, on }: { message: GroupMessage; emoji: string; on: boolean }) => toggleReaction(browserApi(), chatId, message.id, emoji, on),
    onMutate: ({ message }) => setReacting(message.id),
    onSuccess: (message) => live.reactedTo(message),
    onError: (cause) => notifyFailure(t("reactFailed"), failure(cause)),
    onSettled: () => setReacting(null),
  });
  const onReact = (message: GroupMessage, emoji: string, on: boolean) => react.mutate({ message, emoji, on });

  const ended = live.ended !== null;
  const Line = slots?.line;
  const under = useUnder(live.feed, ended);
  const direct = chat.kind === "direct";
  const agentName = chat.agents[0]?.name ?? chat.title;
  // An open document takes the column beside the chat: the thread opens in its sheet meanwhile.
  const threadColumn = wide && doc === null;
  const panel =
    thread !== null ? (
      <ThreadPanel
        key={thread}
        chat={chat}
        me={me}
        feed={live.feed}
        root={thread}
        highlight={highlight}
        loadThread={live.loadThread}
        onSent={live.sent}
        onClose={closeThread}
        expanded={threadFull}
        onExpand={setThreadFull}
        readOnly={ended}
        onReact={onReact}
        reacting={reacting}
        under={under}
        className={threadColumn ? `${CARD} ${threadFull ? "min-w-0 flex-1" : "min-w-[22rem] shrink-0"}` : "h-full"}
        style={threadColumn && !threadFull ? { width: `${threadWidth.share * 100}%` } : undefined}
      />
    ) : null;

  const docPanel =
    doc !== null ? (
      <ChatDocPanel key={doc} chatId={chatId} feed={live.feed} name={doc} me={me} onClose={closeDoc} className={docWide ? `${CARD} w-[min(44rem,48%)] shrink-0` : "h-full"} />
    ) : null;

  return (
    <OpenDocContext.Provider value={openDoc}>
    <AgentActionsContext.Provider value={agentPanels ? openAgent : null}>
    <OpenThreadContext.Provider value={openThread}>
    <div ref={frame} className="flex h-full min-h-0 w-full gap-4" data-testid="chat-view" data-chat-id={chatId} data-stream={live.status}>
      <section aria-labelledby="chat-title" className={`${CARD} min-w-0 flex-1`} hidden={threadColumn && thread !== null && threadFull}>
        <FileDropFrame className="flex min-h-0 flex-1 flex-col" data-testid="chat-drop">
          {Line ? (
            <Line chat={chat} me={me} feed={live.feed} highlight={thread === null ? highlight : null} loadOlder={live.loadOlder} loadThread={live.loadThread}
              onReact={onReact} onThread={openThread} reacting={reacting} under={under} onDetails={() => setMembers(true)} />
          ) : (
            <>
              <ChatHeader chat={chat} me={me} onMembers={() => setMembers(true)} slots={headSlots} />
              {slots?.pinned}
              <MessageList
                chat={chat}
                me={me}
                feed={live.feed}
                highlight={thread === null ? highlight : null}
                loadOlder={live.loadOlder}
                onReact={onReact}
                onThread={openThread}
                onReply={replyTo}
                onQuote={showQuote}
                reacting={reacting}
                under={under}
              />
            </>
          )}
          {ended ? (
            <div role="alert" className="flex flex-wrap items-start gap-3 border-t bg-surface-sunken px-4 py-3 text-sm" data-testid="chat-ended">
              <CircleSlash className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
              <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                <p className="font-medium">{t("endedTitle")}</p>
                {live.ended ? <p className="text-xs break-words text-muted-foreground">{t("hubSays", { message: live.ended })}</p> : null}
              </div>
              <Button asChild variant="outline" size="sm">
                <Link href={chatsHref()}>{t("backToChats")}</Link>
              </Button>
            </div>
          ) : (
            <div className="px-3 pt-1 pb-3">
              <ChatComposer
                className={READING_COLUMN}
                chat={chat}
                me={me}
                replyTo={replying?.id ?? null}
                onSent={(message) => {
                  live.sent(message);
                  setReplying(null);
                }}
                label={t("composerLabel", { title: chat.title })}
                placeholder={slots?.placeholder ?? (direct ? t("directPlaceholder", { name: agentName }) : t("placeholder"))}
                testId="chat-composer"
                focusKey={replying ? `reply-${replyFocus}` : compose}
                replying={replying ? { name: authorLabel(replying.author, me), text: plainMentions(preview(replying.body), chatMentionMarks(chat)), onCancel: () => setReplying(null) } : null}
              />
            </div>
          )}
        </FileDropFrame>
      </section>
      {docWide ? docPanel : null}
      {threadColumn && thread !== null && !threadFull ? <ThreadResizeHandle frame={frame} share={threadWidth.share} onResize={threadWidth.resize} /> : null}
      {threadColumn ? panel : null}
      {!threadColumn ? (
        <Sheet open={thread !== null} onOpenChange={(open) => (open ? undefined : closeThread())}>
          <SheetContent
            side="right"
            showCloseButton={false}
            className={cn("gap-0 p-0 data-[side=right]:w-full", threadFull ? "data-[side=right]:sm:max-w-none" : "data-[side=right]:sm:max-w-2xl")}
            data-testid="chat-thread-sheet"
          >
            <SheetTitle className="sr-only">{t("threadSheet")}</SheetTitle>
            <SheetDescription className="sr-only">{t("threadSheetBody", { title: chat.title })}</SheetDescription>
            <InFrame>{panel}</InFrame>
          </SheetContent>
        </Sheet>
      ) : null}
      {!docWide ? (
        <Sheet open={doc !== null} onOpenChange={(open) => (open ? undefined : closeDoc())}>
          <SheetContent
            side="right"
            showCloseButton={false}
            className="gap-0 p-0 data-[side=right]:w-full data-[side=right]:sm:max-w-lg"
            onCloseAutoFocus={(event) => {
              // The sheet traps the focus until it has closed: only then can the button that opened it take it back.
              if (docOpener.current?.isConnected) {
                event.preventDefault();
                docOpener.current.focus();
              }
            }}
            data-testid="chat-doc-sheet"
          >
            <SheetTitle className="sr-only">{tDoc("sheet")}</SheetTitle>
            <SheetDescription className="sr-only">{tDoc("sheetBody", { name: doc ?? "", title: chat.title })}</SheetDescription>
            <InFrame>{docPanel}</InFrame>
          </SheetContent>
        </Sheet>
      ) : null}
      <MembersSheet chat={chat} me={me} open={members} onOpenChange={setMembers} />
      {agentPanels ? (
        <AgentSheet
          target={agentSheet}
          panels={agentPanels}
          onTab={(tab) => setAgentSheet((current) => (current ? { ...current, tab } : current))}
          onOpenChange={(open) => (open ? undefined : setAgentSheet(null))}
        />
      ) : null}
    </div>
    </OpenThreadContext.Provider>
    </AgentActionsContext.Provider>
    </OpenDocContext.Provider>
  );
}
