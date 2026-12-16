import type { ParamSource } from "@/components/admin/data";
import { MESSAGE_STATES, parseRunId } from "@/components/runs/queries";
import { shortSha, utf8Bytes } from "@/components/runs/run-model";
import { PROJECT_NAME } from "@/lib/queries";

import {
  type Decision,
  HUB_DECISION_CATEGORIES,
  INBOX_HANDLERS,
  INBOX_PAGE,
  type InboxHandler,
  type InboxQuery,
  MAX_ANSWER_BYTES,
  INBOX_KINDS,
  type Notification,
  type InboxKind,
} from "./queries";

const MAX_PAGE = 2000;
export const MAX_QUERY_CHARS = 200;

export type InboxFilters = {
  kind: InboxKind | null;
  project: string | null;
  unread: boolean;
  q: string;
  run: number | null;
  page: number;
  decision: number | null;
  proposal: number | null;
  handler: InboxHandler | null;
};

export const NO_FILTERS: InboxFilters = {
  kind: null,
  project: null,
  unread: false,
  q: "",
  run: null,
  page: 1,
  decision: null,
  proposal: null,
  handler: null,
};

export function isInboxKind(value: string | null): value is InboxKind {
  return (INBOX_KINDS as readonly string[]).includes(value ?? "");
}

export function readInboxFilters(source: ParamSource): InboxFilters {
  const kind = source.get("kind");
  const project = source.get("project")?.trim() ?? "";
  const page = Number(source.get("page") ?? "1");
  const handler = source.get("handler");
  return {
    kind: isInboxKind(kind) ? kind : null,
    project: PROJECT_NAME.test(project) ? project : null,
    unread: source.get("unread") === "1",
    q: [...(source.get("q")?.trim() ?? "")].slice(0, MAX_QUERY_CHARS).join("").trim(),
    run: parseRunId(source.get("run")?.trim() ?? ""),
    page: Number.isInteger(page) && page >= 1 && page <= MAX_PAGE ? page : 1,
    decision: parseRunId(source.get("decision")?.trim() ?? ""),
    proposal: parseRunId(source.get("proposal")?.trim() ?? ""),
    handler: (INBOX_HANDLERS as readonly string[]).includes(handler ?? "") ? (handler as InboxHandler) : null,
  };
}

export function inboxSearch(filters: InboxFilters): string {
  const params = new URLSearchParams();
  if (filters.decision !== null) params.set("decision", String(filters.decision));
  if (filters.proposal !== null) params.set("proposal", String(filters.proposal));
  if (filters.kind) params.set("kind", filters.kind);
  if (filters.project) params.set("project", filters.project);
  if (filters.unread) params.set("unread", "1");
  if (filters.handler) params.set("handler", filters.handler);
  if (filters.run !== null) params.set("run", String(filters.run));
  if (filters.q) params.set("q", filters.q);
  if (filters.page > 1) params.set("page", String(filters.page));
  const text = params.toString();
  return text ? `?${text}` : "";
}

export function isFiltered(filters: InboxFilters): boolean {
  const { kind, project, unread, q, run, handler } = filters;
  return kind !== null || project !== null || unread || q !== "" || run !== null || handler !== null;
}

export function inboxQuery(filters: InboxFilters): InboxQuery {
  return {
    kind: filters.kind,
    project: filters.project,
    unread: filters.unread,
    q: filters.q,
    run: filters.run,
    handler: filters.handler,
    limit: INBOX_PAGE,
    offset: (filters.page - 1) * INBOX_PAGE,
  };
}

export function isOpenDecision(notification: Pick<Notification, "kind" | "decision_state">): boolean {
  return notification.kind === "decision" && notification.decision_state === "open";
}

export function isOpenProposal(notification: Pick<Notification, "kind" | "proposal_state">): boolean {
  return notification.kind === "proposal" && notification.proposal_state === "open";
}

export function isOpenItem(notification: Pick<Notification, "item_state">): boolean {
  return notification.item_state === "open";
}

export function isWaiting(notification: Pick<Notification, "kind" | "decision_state" | "proposal_state" | "item_state">): boolean {
  return isOpenDecision(notification) || isOpenProposal(notification) || isOpenItem(notification);
}

export function splitInbox(notifications: readonly Notification[]): {
  waiting: Notification[];
  rest: Notification[];
  reports: Notification[];
} {
  const waiting: Notification[] = [];
  const rest: Notification[] = [];
  const reports: Notification[] = [];
  for (const notification of notifications) {
    (isWaiting(notification) ? waiting : notification.report ? reports : rest).push(notification);
  }
  return { waiting, rest, reports };
}

export function dayKey(iso: string, timeZone: string): string {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date(iso));
  const part = (type: string) => parts.find((item) => item.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")}`;
}

export function daysBefore(key: string, today: string): number {
  return Math.round((Date.parse(`${today}T00:00:00Z`) - Date.parse(`${key}T00:00:00Z`)) / 86_400_000);
}

export type InboxEntry =
  | { type: "single"; notification: Notification }
  | { type: "run"; key: string; project: string | null; runId: number; notifications: Notification[]; unread: number };

export type InboxDay = { key: string; entries: InboxEntry[]; total: number; unread: number };

export function groupInbox(notifications: readonly Notification[], timeZone: string): InboxDay[] {
  const days = new Map<string, { key: string; entries: (InboxEntry & { type: "run" })[]; total: number; unread: number }>();
  const runs = new Map<string, InboxEntry & { type: "run" }>();
  for (const notification of notifications) {
    const key = dayKey(notification.created_at, timeZone);
    let day = days.get(key);
    if (!day) {
      day = { key, entries: [], total: 0, unread: 0 };
      days.set(key, day);
    }
    const unread = notification.read_at === null ? 1 : 0;
    day.total += 1;
    day.unread += unread;
    const runKey = notification.run_id !== null ? `${key}/${notification.project ?? ""}#${notification.run_id}` : `${key}/id${notification.id}`;
    const found = runs.get(runKey);
    if (found) {
      found.notifications.push(notification);
      found.unread += unread;
      continue;
    }
    const entry = { type: "run" as const, key: runKey, project: notification.project, runId: notification.run_id ?? 0, notifications: [notification], unread };
    runs.set(runKey, entry);
    day.entries.push(entry);
  }
  return [...days.values()].map((day) => ({
    ...day,
    entries: day.entries.map((entry): InboxEntry =>
      entry.notifications.length === 1 ? { type: "single", notification: entry.notifications[0] } : entry,
    ),
  }));
}

const ASKING_NOTICES: ReadonlySet<string> = new Set(["canvas_baseline", "browser_needs_login", "srs_review"]);

export function opensByItself(notification: Pick<Notification, "kind" | "notice_kind" | "details" | "project" | "read_at">): boolean {
  if (notification.kind !== "notice" || notification.read_at !== null) return false;
  if (mergeAsk(notification) !== null) return true;
  return notification.notice_kind != null && ASKING_NOTICES.has(notification.notice_kind);
}

export function snippet(body: string | null): string | null {
  if (!body) return null;
  const line = body
    .split("\n")
    .map((text) => text.replace(/^\s*(?:[#>*-]+|\d+\.)\s*/, "").replace(/[*_`]/g, "").trim())
    .find((text) => text !== "");
  return line ?? null;
}

export function unreadIds(notifications: readonly Notification[], limit = 500): number[] {
  return notifications.filter((notification) => notification.read_at === null).map((notification) => notification.id).slice(0, limit);
}

export function notificationOfProposal(notifications: readonly Notification[], id: number): Notification | null {
  return notifications.find((notification) => notification.kind === "proposal" && notification.proposal_id === id) ?? null;
}

export function notificationOfDecision(notifications: readonly Notification[], id: number): Notification | null {
  return notifications.find((notification) => notification.kind === "decision" && notification.decision_id === id) ?? null;
}

export { type MachineFacts, machineFacts, type NoticeFacts, noticeFacts, type PluginFacts, pluginFacts } from "./notice-details";

export function isBranchNotice(notification: Pick<Notification, "notice_kind">): boolean {
  return (
    notification.notice_kind === "push_default_branch" ||
    notification.notice_kind === "merge_default_branch" ||
    notification.notice_kind === "merge_paused" ||
    notification.notice_kind === "merge_held"
  );
}

export const COMMITS_SHOWN = 5;

export const shortCommit = shortSha;

export function bellNumber(unread: number): string {
  return unread > 99 ? "99+" : String(unread);
}

export type AnswerProblem = "empty" | "option" | "waits" | "long" | null;

export function optionWaits(decision: Pick<Decision, "options">, key: string | null): boolean {
  return key !== null && decision.options.some((option) => option.key === key && option.waits === true);
}

export function isHubDecision(decision: Pick<Decision, "category">): boolean {
  return (HUB_DECISION_CATEGORIES as readonly string[]).includes(decision.category);
}

export function runLinkWords(decision: Pick<Decision, "category" | "plan_id">) {
  if (decision.category === "triage") return "triageRunLink" as const;
  if (decision.category === "release") return "releaseRunLink" as const;
  return decision.plan_id === null ? ("authorRunLink" as const) : ("runLink" as const);
}

export function answerProblem(option: string | null, text: string, hub = false, waits = false): AnswerProblem {
  if (option === null && text.trim() === "") return "empty";
  if (option === null && hub) return "option";
  if (waits && text.trim() !== "") return "waits";
  if (utf8Bytes(text.trim()) > MAX_ANSWER_BYTES) return "long";
  return null;
}

export function answerBody(option: string | null, text: string, asRule = false): { option?: string; text?: string; as_rule?: boolean } {
  const words = text.trim();
  return { ...(option !== null ? { option } : {}), ...(words ? { text: words } : {}), ...(asRule ? { as_rule: true } : {}) };
}

const NO_RULE = ["merge", "deploy", "credential", "access", "delete_data", "live_migration", "external_send", "spend_money", "wait"] as const;

export function mayBeRule(decision: Pick<Decision, "category" | "options" | "credential_request">, option: string | null): boolean {
  if ((NO_RULE as readonly string[]).includes(decision.category) || isHubDecision(decision) || decision.credential_request) return false;
  return !optionWaits(decision, option);
}

export type AnswerAccess = "answer" | "notOwner" | "closed" | "runGone";

export function askedOf(decision: Pick<Decision, "owner"> & Partial<Pick<Decision, "asked_of">>): string {
  return decision.asked_of ?? decision.owner;
}

export function mayForward(
  decision: Pick<Decision, "state" | "owner" | "category" | "project"> & Partial<Pick<Decision, "asked_of">>,
  login: string | null,
  adminOf: readonly string[],
): boolean {
  if (decision.state !== "open" || login === null || isHubDecision(decision)) return false;
  return login === askedOf(decision) || adminOf.includes(decision.project);
}

export function answerAccess(
  decision: Pick<Decision, "state" | "owner" | "run_state" | "category"> & Partial<Pick<Decision, "asked_of">>,
  login: string | null,
): AnswerAccess {
  if (decision.state !== "open") return "closed";
  if (login === null || login !== askedOf(decision)) return "notOwner";
  if (isHubDecision(decision)) return "answer";
  // idle: a local session whose turn ended; it takes the answer at its next turn.
  if (decision.run_state !== "parked" && decision.run_state !== "idle" && !(MESSAGE_STATES as readonly string[]).includes(decision.run_state)) return "runGone";
  return "answer";
}

export function chosenOption(decision: Pick<Decision, "options" | "answer_option">) {
  if (decision.answer_option === null) return null;
  return decision.options.find((option) => option.key === decision.answer_option) ?? null;
}

export function initialOption(decision: Pick<Decision, "options" | "recommended">): string | null {
  const key = decision.recommended ?? decision.options.find((option) => option.recommended)?.key ?? null;
  return key !== null && decision.options.some((option) => option.key === key) ? key : null;
}

export type ParkTiming = { kind: "parksIn"; ms: number } | { kind: "parked"; at: string } | null;

export function parkTiming(decision: Pick<Decision, "state" | "run_state">, parksAt: string | null, now: number | null): ParkTiming {
  if (decision.state !== "open" || parksAt === null) return null;
  if (decision.run_state === "parked") return { kind: "parked", at: parksAt };
  if (decision.run_state !== "waiting" || now === null) return null;
  return { kind: "parksIn", ms: Math.max(0, Date.parse(parksAt) - now) };
}

export type MergeAsk = "sample" | "release" | "revert" | "resume";

export function mergeAsk(notification: Pick<Notification, "notice_kind" | "details" | "project">): MergeAsk | null {
  if (!notification.project) return null;
  if (notification.notice_kind === "merge_paused") return typeof notification.details?.repo === "string" ? "resume" : null;
  if (notification.notice_kind !== "merge_default_branch") return null;
  const ask = notification.details?.ask;
  return ask === "sample" || ask === "release" || ask === "revert" ? ask : null;
}
