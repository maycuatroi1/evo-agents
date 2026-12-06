import { planEntries, isRecord } from "./trace-events";
import type { RunEvent } from "./queries";
import { parentOf, type RunTask } from "./run-tasks";

export type SoFarSource = "checklist" | "subagent" | "done_when";

export type SoFarItem = {
  key: string;
  text: string;
  source: SoFarSource;
  agent: { name: string | null; id: string | null } | null;
  failed?: boolean;
};

export type StepSoFar = {
  done: SoFarItem[];
  now: SoFarItem[];
  next: SoFarItem[];
  sources: SoFarSource[];
  at: string | null;
  empty: boolean;
};

const FAILED_REPORT = /^\s*result:\s*fail\b/im;

const newer = (a: string | null, b: string | null) => (a === null ? b : b === null ? a : Date.parse(b) > Date.parse(a) ? b : a);

export function latestChecklist(events: readonly Pick<RunEvent, "kind" | "body" | "at">[]): { entries: ReturnType<typeof planEntries>; at: string } | null {
  for (let index = events.length - 1; index >= 0; index--) {
    const event = events[index];
    if (event.kind !== "plan" || parentOf(event) !== null || !isRecord(event.body)) continue;
    const entries = planEntries(event.body);
    if (entries.length > 0) return { entries, at: event.at };
  }
  return null;
}

export function stepSoFar({
  events,
  tasks,
  active,
  doneWhen,
  since = null,
}: {
  events: readonly Pick<RunEvent, "kind" | "body" | "at">[];
  tasks: readonly RunTask[];
  active: boolean;
  doneWhen: readonly string[];
  since?: number | null;
}): StepSoFar {
  const done: SoFarItem[] = [];
  const now: SoFarItem[] = [];
  const next: SoFarItem[] = [];
  const sources = new Set<SoFarSource>();
  let at: string | null = null;

  const checklist = latestChecklist(events);
  if (checklist) {
    sources.add("checklist");
    at = newer(at, checklist.at);
    checklist.entries.forEach((entry, index) => {
      const item: SoFarItem = { key: `c${index}`, text: entry.content, source: "checklist", agent: null };
      if (entry.status === "completed") done.push(item);
      else if (entry.status === "in_progress") now.push({ ...item, agent: { name: null, id: null } });
      else next.push(item);
    });
  }

  for (const task of tasks) {
    if (task.kind !== "agent") continue;
    const running = task.status === "running" && active;
    if (!running && since !== null && Date.parse(task.endedAt ?? task.startedAt) < since) continue;
    sources.add("subagent");
    if (running) {
      // What it was handed, not its last tool call: the lanes below show that.
      now.push({ key: `a${task.id}`, text: task.name, source: "subagent", agent: { name: task.name, id: task.id } });
      at = newer(at, task.startedAt);
    } else {
      const failed = task.status === "failed" || FAILED_REPORT.test(task.result ?? "");
      done.push({ key: `a${task.id}`, text: task.summary ?? task.name, source: "subagent", agent: { name: task.name, id: task.id }, failed });
      at = newer(at, task.endedAt ?? task.startedAt);
    }
  }

  if (next.length === 0 && doneWhen.length > 0) {
    sources.add("done_when");
    doneWhen.forEach((sentence, index) => next.push({ key: `w${index}`, text: sentence, source: "done_when", agent: null }));
  }

  return { done, now, next, sources: (["checklist", "subagent", "done_when"] as const).filter((source) => sources.has(source)), at, empty: done.length + now.length + next.length === 0 };
}
