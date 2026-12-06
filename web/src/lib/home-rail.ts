import type { components } from "@/lib/api/schema";

type Summary = components["schemas"]["ChatSummary"];
type Brief = components["schemas"]["WorkBrief"];

export const FAILED_NEEDS_YOU_MS = 7 * 86_400_000;

export const EARLIER_SHOWN = 8;

export const GROUPS_SHOWN = 6;

export type RailSection = "needsYou" | "running" | "thisWeek" | "earlier";
export const RAIL_SECTIONS: readonly RailSection[] = ["needsYou", "running", "thisWeek", "earlier"];

export type HomeRail = Record<RailSection, Summary[]> & { groups: Summary[] };

export function lastActive(chat: Pick<Summary, "last_message_at" | "created_at">): number {
  return Date.parse(chat.last_message_at ?? chat.created_at);
}

export function needsYou(work: Pick<Brief, "status" | "outcome">, activeAt: number, now: number): boolean {
  if (work.status === "needs_person") return true;
  if (work.status === "failed") return now - activeAt <= FAILED_NEEDS_YOU_MS;
  return work.status === "done" && work.outcome === "not_met";
}

function dayIn(at: number, timeZone: string): { utc: number; weekday: number } {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date(at));
  const part = (type: string) => parts.find((item) => item.type === type)?.value ?? "";
  const utc = Date.parse(`${part("year")}-${part("month")}-${part("day")}T00:00:00Z`);
  return { utc, weekday: (new Date(utc).getUTCDay() + 6) % 7 };
}

export function inThisWeek(at: number, now: number, timeZone: string): boolean {
  const today = dayIn(now, timeZone);
  const weekStart = today.utc - today.weekday * 86_400_000;
  const day = dayIn(at, timeZone).utc;
  return day >= weekStart && day <= today.utc;
}

export function sectionOf(chat: Summary & { work: Brief }, now: number, timeZone: string): RailSection {
  const at = lastActive(chat);
  if (needsYou(chat.work, at, now)) return "needsYou";
  if (chat.work.status === "running") return "running";
  return inThisWeek(at, now, timeZone) ? "thisWeek" : "earlier";
}

export function railTitle(title: string): string {
  let text = title.trim();
  text = text.replace(/^[^:\n]{1,80}? \+ @[\w.-]+(?:,? @[\w.-]+)*:\s*/u, "");
  text = text.replace(/^(?:@[\w.-]+[\s,:]*)+/u, "");
  text = text.replace(/(?:\s*\(?<?https?:\/\/\S+)+\s*$/u, "");
  text = text.trim();
  return text || title.trim();
}

export function railMatches(chat: Pick<Summary, "title"> & { work?: Pick<Brief, "title"> | null }, query: string): boolean {
  const wanted = query.trim().toLowerCase();
  if (!wanted) return true;
  const title = chat.work?.title ?? chat.title;
  return title.toLowerCase().includes(wanted) || railTitle(title).toLowerCase().includes(wanted);
}

export function homeRail(chats: readonly Summary[], handle: string, now: number, timeZone: string, query = ""): HomeRail {
  const rail: HomeRail = {
    needsYou: [],
    running: [],
    thisWeek: [],
    earlier: [],
    groups: [],
  };
  for (const chat of chats) {
    if (!chat.agents.includes(handle) || !railMatches(chat, query)) continue;
    if (chat.kind === "work" && chat.work) rail[sectionOf({ ...chat, work: chat.work }, now, timeZone)].push(chat);
    else if (chat.kind === "group" || chat.kind === "settle") rail.groups.push(chat);
  }
  return rail;
}
