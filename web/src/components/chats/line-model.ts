import type { Chat, ChatAuthor, GroupMessage } from "@/lib/chats";

import { type Feed, mainMessages } from "./feed-model";

export const RUN_ON_MS = 5 * 60_000;
export const QUOTE_CHARS = 120;

export function authorKey(author: Pick<ChatAuthor, "kind" | "login" | "handle" | "name">): string {
  if (author.kind === "person") return `person:${(author.login ?? author.name).toLowerCase()}`;
  if (author.kind === "agent") return `agent:${author.handle ?? author.name}`;
  if (author.kind === "guest") return `guest:${author.name}`;
  return author.kind;
}

export const threadOf = (message: Pick<GroupMessage, "id" | "thread_root_id">) => message.thread_root_id ?? message.id;

const bySeq = (a: GroupMessage, b: GroupMessage) => a.seq - b.seq;

export function lineMessages(feed: Feed, kind: Chat["kind"]): GroupMessage[] {
  if (kind !== "direct") return mainMessages(feed);
  const from = feed.oldestSeq ?? 0;
  return [...feed.entries.values()]
    .map((entry) => entry.message)
    .filter((message) => message.seq >= from)
    .sort(bySeq);
}

export function runsOn(before: GroupMessage | null | undefined, message: GroupMessage, sameDay: boolean): boolean {
  if (!before || !sameDay || authorKey(before.author) !== authorKey(message.author)) return false;
  const gap = Date.parse(message.created_at) - Date.parse(before.created_at);
  return gap >= 0 && gap <= RUN_ON_MS;
}

export type Quote = { root: number; message: GroupMessage | null };

export function quotes(line: readonly GroupMessage[], feed: Feed): Map<number, Quote> {
  const threads = new Map<number, GroupMessage[]>();
  for (const { message } of feed.entries.values()) {
    const root = threadOf(message);
    threads.set(root, [...(threads.get(root) ?? []), message]);
  }
  const found = new Map<number, Quote>();
  line.forEach((message, index) => {
    const root = message.thread_root_id;
    if (root === null) return;
    const above = line[index - 1];
    if (above && threadOf(above) === root) return;
    const earlier = (threads.get(root) ?? []).filter((item) => item.seq < message.seq).sort(bySeq);
    const author = authorKey(message.author);
    const answered = earlier.findLast((item) => authorKey(item.author) !== author) ?? earlier.find((item) => item.id === root) ?? null;
    found.set(message.id, { root, message: answered });
  });
  return found;
}

export function preview(markdown: string, max = QUOTE_CHARS): string {
  const flat = markdown
    .replace(/^[ \t]*(?:`{3,}|~{3,})[^\n]*$/gm, " ")
    .replace(/^[ \t]*(?:[-*_][ \t]*){3,}$/gm, " ")
    .replace(/^[ \t]*(?:#{1,6}[ \t]+|>[ \t]?|[-*+][ \t]+(?:\[[ xX]\][ \t]+)?|\d{1,9}[.)][ \t]+)/gm, "")
    .replace(/!?\[([^\]\n]*)\]\([^)\n]*\)/g, "$1")
    .replace(/<((?:https?|mailto):[^>\s]+)>/g, "$1")
    .replace(/(`+)(.+?)\1/g, "$2")
    .replace(/(\*\*|~~)(\S(?:.*?\S)?)\1/g, "$2")
    .replace(/(^|[^\w*_])([*_])([^*_\s](?:[^*_]*?[^*_\s])?)\2(?![\w*_])/g, "$1$3")
    .replace(/\s+/g, " ")
    .trim();
  return flat.length <= max ? flat : `${flat.slice(0, max - 1).trimEnd()}…`;
}
