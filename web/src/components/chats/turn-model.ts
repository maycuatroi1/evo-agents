import type { components } from "@/lib/api/schema";
import type { ChatProgress, GroupMessage } from "@/lib/chats";

/**
 * The turn of an agent's chat run in its thread (docs/hub.md, Group chats; `chats.service.turns` of the hub), by rule
 * from what the hub sends: while it works, one line under the message it took that says for how long and what it does
 * now; once it ends done, nothing, except what it changed next to its pull requests; once it failed, was lost or was
 * stopped, the hub's message that says so drawn as one compact line in place of its bubble.
 */

export type ChatTurn = components["schemas"]["ChatTurn"];
export type ChatActivity = components["schemas"]["ChatActivity"];

/** The ends the hub's message of a turn says, which the thread draws as one line. */
const ENDED: ReadonlySet<ChatTurn["state"]> = new Set(["failed", "lost", "cancelled"]);

/** A duration as the turn line's clock reads it: under a minute in seconds, then minutes and seconds, then hours. */
export type Clock = { key: "seconds" | "minutes" | "hours"; values: { hours: number; minutes: number; seconds: number } };

export function turnClock(ms: number): Clock {
  const total = Math.max(0, Math.floor(ms / 1000));
  const values = { hours: Math.floor(total / 3600), minutes: Math.floor((total % 3600) / 60), seconds: total % 60 };
  if (values.hours > 0) return { key: "hours", values };
  if (values.minutes > 0) return { key: "minutes", values };
  return { key: "seconds", values };
}

/** When the clock of a working turn counts from: its agent's start, else the step's. */
export function turnStart(item: Pick<ChatProgress, "started_at" | "since">): number {
  return Date.parse(item.started_at ?? item.since);
}

/** The turn a hub message says ended without an answer (failed, lost or stopped), the reader allowed to read it. */
export function endedTurn(message: Pick<GroupMessage, "author" | "turn">): ChatTurn | null {
  const turn = message.turn ?? null;
  return message.author.kind === "hub" && turn !== null && ENDED.has(turn.state) ? turn : null;
}

/** How long an ended turn's agent worked, in ms; null when it never started. */
export function turnLength(turn: Pick<ChatTurn, "started_at" | "finished_at">): number | null {
  if (!turn.started_at || !turn.finished_at) return null;
  return Math.max(0, Date.parse(turn.finished_at) - Date.parse(turn.started_at));
}

/** What a turn that ended done changed in its repos, on its last message; null when it changed nothing. */
export function turnChanges(message: Pick<GroupMessage, "turn">): (NonNullable<ChatTurn["diffstat"]> & { run: number }) | null {
  const turn = message.turn;
  if (!turn || turn.state !== "done" || !turn.diffstat || turn.diffstat.files <= 0) return null;
  return { ...turn.diffstat, run: turn.run_id };
}
