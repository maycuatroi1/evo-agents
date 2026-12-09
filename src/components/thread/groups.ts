import type { Translate } from "@/lib/i18n";
import type { InboxThread, WaitReason } from "@/lib/thread/inbox";
import type { ThreadGroup } from "../ui/ThreadList";
import { crewStatusLabel } from "./labels";

// The thread list of Home and the desk, grouped as the person reads it: what needs them, what the crew is working
// on, then the rest. Server-safe, so the pages build it with their own translator.

const WAIT_KEY = {
  angle_gate: "wait.angle_gate",
  dlp_block: "wait.dlp_block",
  confirm_spend: "wait.confirm_spend",
  approval: "wait.approval",
  signoff: "wait.signoff",
} as const satisfies Record<WaitReason, string>;

export function waitLabel(t: Translate, reason: WaitReason): string {
  return t(WAIT_KEY[reason]);
}

export function threadGroups(t: Translate, threads: InboxThread[]): ThreadGroup[] {
  const item = (th: InboxThread) => ({
    id: th.id,
    title: th.title,
    href: `/create/${th.id}`,
    agent: th.agent ?? undefined,
    status: th.waiting[0] ? waitLabel(t, th.waiting[0]) : (th.line ?? (th.crew ? crewStatusLabel(t, th.crew) : undefined)),
    progress: th.progress ?? undefined,
  });
  const needs = threads.filter((th) => th.waiting.length > 0);
  const working = threads.filter((th) => th.waiting.length === 0 && th.crew === "running");
  const rest = threads.filter((th) => th.waiting.length === 0 && th.crew !== "running");
  return [
    { label: t("threads.needsYou", { count: needs.length }), threads: needs.map(item) },
    { label: t("threads.working", { count: working.length }), threads: working.map(item) },
    { label: t("threads.recent"), threads: rest.map(item) },
  ];
}
