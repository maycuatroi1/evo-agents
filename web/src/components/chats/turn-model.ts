import type { components } from "@/lib/api/schema";
import type { ChatProgress, GroupMessage } from "@/lib/chats";

export type ChatTurn = components["schemas"]["ChatTurn"];
export type ChatActivity = components["schemas"]["ChatActivity"];

const ENDED: ReadonlySet<ChatTurn["state"]> = new Set(["failed", "lost", "cancelled"]);

export type Clock = { key: "seconds" | "minutes" | "hours"; values: { hours: number; minutes: number; seconds: number } };

export function turnClock(ms: number): Clock {
  const total = Math.max(0, Math.floor(ms / 1000));
  const values = { hours: Math.floor(total / 3600), minutes: Math.floor((total % 3600) / 60), seconds: total % 60 };
  if (values.hours > 0) return { key: "hours", values };
  if (values.minutes > 0) return { key: "minutes", values };
  return { key: "seconds", values };
}

export function turnStart(item: Pick<ChatProgress, "started_at" | "since">): number {
  return Date.parse(item.started_at ?? item.since);
}

export function endedTurn(message: Pick<GroupMessage, "author" | "turn">): ChatTurn | null {
  const turn = message.turn ?? null;
  return message.author.kind === "hub" && turn !== null && ENDED.has(turn.state) ? turn : null;
}

export function turnLength(turn: Pick<ChatTurn, "started_at" | "finished_at">): number | null {
  if (!turn.started_at || !turn.finished_at) return null;
  return Math.max(0, Date.parse(turn.finished_at) - Date.parse(turn.started_at));
}

export function turnChanges(message: Pick<GroupMessage, "turn">): (NonNullable<ChatTurn["diffstat"]> & { run: number }) | null {
  const turn = message.turn;
  if (!turn || turn.state !== "done" || !turn.diffstat || turn.diffstat.files <= 0) return null;
  return { ...turn.diffstat, run: turn.run_id };
}
