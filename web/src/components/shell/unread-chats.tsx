"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useTranslations } from "next-intl";

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { browserApi } from "@/lib/api/browser";
import { chatHref, chatsHref, chatsQuery } from "@/lib/chat-keys";
import { chatName, type ChatSummary } from "@/lib/chats";

import { CountPill } from "./count-marks";

export const UNREAD_CHATS_SHOWN = 6;

type Tally = { chats: number; unread: number };
export type UnreadChats = {
  top: { id: number; name: string; unread: number }[];
  settle: Tally | null;
  more: Tally | null;
};

function tally(chats: readonly Pick<ChatSummary, "unread">[]): Tally | null {
  return chats.length ? { chats: chats.length, unread: chats.reduce((sum, chat) => sum + chat.unread, 0) } : null;
}

export function unreadByChat(
  chats: readonly Pick<ChatSummary, "id" | "title" | "kind" | "unread" | "direct_agent" | "last_message_at">[],
  shown = UNREAD_CHATS_SHOWN,
): UnreadChats {
  const unread = chats.filter((chat) => chat.unread > 0);
  const own = unread
    .filter((chat) => chat.kind !== "settle")
    .sort((a, b) => b.unread - a.unread || (b.last_message_at ?? "").localeCompare(a.last_message_at ?? ""));
  return {
    top: own.slice(0, shown).map((chat) => ({ id: chat.id, name: chatName(chat), unread: chat.unread })),
    settle: tally(unread.filter((chat) => chat.kind === "settle")),
    more: tally(own.slice(shown)),
  };
}

const ROW = "cursor-pointer justify-between gap-3";

function UnreadChatRows({ onNavigate }: { onNavigate: () => void }) {
  const t = useTranslations("nav");
  const { data } = useQuery(chatsQuery(browserApi));
  if (!data) return null;
  const { top, settle, more } = unreadByChat(data);
  const said = (name: string, count: number) => `${name}, ${t("counts.unreadChats", { count })}`;
  const tallies = [
    { key: "settle", tally: settle, name: (count: number) => t("unread.settle", { count }) },
    { key: "more", tally: more, name: (count: number) => t("unread.more", { count }) },
  ].filter((row): row is typeof row & { tally: Tally } => row.tally !== null);
  return (
    <>
      {top.map((chat) => (
        <DropdownMenuItem key={chat.id} asChild>
          <Link
            href={chatHref(chat.id)}
            onClick={onNavigate}
            aria-label={said(chat.name, chat.unread)}
            data-testid="nav-unread-chat"
            data-chat-id={chat.id}
            className={ROW}
          >
            <span className="min-w-0 truncate">{chat.name}</span>
            <CountPill count="unreadChats" value={chat.unread} />
          </Link>
        </DropdownMenuItem>
      ))}
      {tallies.length ? <DropdownMenuSeparator /> : null}
      {tallies.map(({ key, tally: row, name }) => (
        <DropdownMenuItem key={key} asChild>
          <Link
            href={chatsHref()}
            onClick={onNavigate}
            aria-label={said(name(row.chats), row.unread)}
            data-testid={`nav-unread-${key}`}
            className={ROW}
          >
            <span className="min-w-0 truncate text-muted-foreground">{name(row.chats)}</span>
            <CountPill count="unreadChats" value={row.unread} />
          </Link>
        </DropdownMenuItem>
      ))}
    </>
  );
}

export function UnreadChatsMenu({ value, testId, onNavigate }: { value: number; testId: string; onNavigate: () => void }) {
  const t = useTranslations("nav");
  return (
    <DropdownMenu modal={false}>
      <Tooltip>
        <TooltipTrigger asChild>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              aria-label={t("unread.title")}
              data-testid={`${testId}-menu`}
              className="absolute top-1/2 right-1.5 flex -translate-y-1/2 cursor-pointer items-center rounded-full outline-hidden ring-sidebar-ring hover:brightness-95 focus-visible:ring-2 group-data-[collapsible=icon]:hidden"
            >
              <CountPill count="unreadChats" value={value} testId={`${testId}-count`} />
            </button>
          </DropdownMenuTrigger>
        </TooltipTrigger>
        <TooltipContent side="right" align="center">
          {t("unread.title")}
        </TooltipContent>
      </Tooltip>
      <DropdownMenuContent side="right" align="start" sideOffset={8} className="w-64" data-testid={`${testId}-unread`}>
        <DropdownMenuLabel className="text-[11px] leading-4 font-semibold tracking-[0.06em] text-fg-subtle uppercase">
          {t("unread.title")}
        </DropdownMenuLabel>
        <UnreadChatRows onNavigate={onNavigate} />
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
