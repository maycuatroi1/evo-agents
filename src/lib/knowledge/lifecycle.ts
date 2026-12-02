import type { Role } from "@/db/access";

// The lifecycle of a space's knowledge, the parts with no database: the brain's layers, the knowledge documents, the
// Drive's files and the P.O.P templates each carry a status and a window of validity. An edit makes a draft; the
// Creative Director approves it; the agents read only what is approved and inside its window, and whatever is left
// out is named with why, so a person sees what the crew did not get.

export const KNOWLEDGE_STATUSES = ["draft", "in_review", "approved", "expired"] as const;
export type KnowledgeStatus = (typeof KNOWLEDGE_STATUSES)[number];

/** What kind of knowledge an item is: a layer of the brain, a document, a file of the Drive, a P.O.P template. */
export type KnowledgeKind = "layer" | "doc" | "drive" | "pop";

/** The role that approves knowledge: the Creative Director, and the CMO above them. */
export const APPROVER: Role = "creative_director";

// The ranks of src/db/access.ts, kept here so the browser can import this module without the database client.
const RANK: Record<Role, number> = { viewer: 0, member: 1, team_lead: 2, creative_director: 3, cmo: 4 };
const atLeast = (role: Role, needed: Role) => RANK[role] >= RANK[needed];

/** May `role` approve knowledge. */
export const canApprove = (role: Role) => atLeast(role, APPROVER);

/** How many days ahead the inbox tells of knowledge or usage rights that run out. */
export const NOTICE_DAYS = 30;
const DAY = 86_400_000;

export interface Lifecycle {
  status: KnowledgeStatus;
  /** The first moment the item holds; null: since always. */
  validFrom: Date | string | null;
  /** The last moment the item holds; null: no end. */
  validUntil: Date | string | null;
  /** When its source deleted it (a Drive file gone from the company drive); null while it is there. */
  removedAt?: Date | string | null;
}

/** Why an item is not given to the agents now; null when it is. */
export type Exclusion = "draft" | "in_review" | "expired" | "not_yet" | "removed";

const at = (v: Date | string | null | undefined): number | null => {
  if (v === null || v === undefined) return null;
  const t = new Date(v).getTime();
  return Number.isNaN(t) ? null : t;
};

/** Why the agents may not read `item` at `now`, or null when they may. A removed item is gone whatever its status;
 * a draft or one in review was never approved; an approved one is read only inside its window. */
export function exclusionOf(item: Lifecycle, now = new Date()): Exclusion | null {
  if (at(item.removedAt) !== null) return "removed";
  if (item.status === "draft" || item.status === "in_review") return item.status;
  if (item.status === "expired") return "expired";
  const from = at(item.validFrom);
  const until = at(item.validUntil);
  if (from !== null && from > now.getTime()) return "not_yet";
  if (until !== null && until <= now.getTime()) return "expired";
  return null;
}

/** May the agents read it now: approved, inside its window, still in its source. */
export function readableByAgents(item: Lifecycle, now = new Date()): boolean {
  return exclusionOf(item, now) === null;
}

/** The status a person sees: an approved item past its window reads as expired. */
export function shownStatus(item: Lifecycle, now = new Date()): KnowledgeStatus {
  return exclusionOf(item, now) === "expired" ? "expired" : item.status;
}

/** Days until an approved item's window ends, when it ends within NOTICE_DAYS; null otherwise. */
export function daysLeft(validUntil: Date | string | null, now = new Date(), within = NOTICE_DAYS): number | null {
  const until = at(validUntil);
  if (until === null || until <= now.getTime()) return null;
  const days = Math.ceil((until - now.getTime()) / DAY);
  return days <= within ? days : null;
}

export type Transition = "submit" | "approve" | "reject" | "expire";

/** The status `action` moves an item to, or why it may not: a person submits a draft, the Creative Director approves
 * or sends back what is in review, and retires what is approved. */
export function transition(status: KnowledgeStatus, action: Transition, role: Role): { ok: true; status: KnowledgeStatus } | { ok: false; error: string } {
  const approver = atLeast(role, APPROVER);
  if (action === "submit") {
    if (status !== "draft") return { ok: false, error: "only a draft is sent for review" };
    return { ok: true, status: "in_review" };
  }
  if (!approver) return { ok: false, error: "the Creative Director approves knowledge" };
  if (action === "approve") {
    if (status !== "draft" && status !== "in_review") return { ok: false, error: "only a draft or one in review is approved" };
    return { ok: true, status: "approved" };
  }
  if (action === "reject") {
    if (status !== "in_review") return { ok: false, error: "only what is in review is sent back" };
    return { ok: true, status: "draft" };
  }
  if (status !== "approved") return { ok: false, error: "only approved knowledge is retired" };
  return { ok: true, status: "expired" };
}

/** A window as a form sends it: two dates YYYY-MM-DD or empty. The start holds from its first moment and the end to
 * its last, UTC. */
export function parseWindow(v: { validFrom?: unknown; validUntil?: unknown }): { ok: true; validFrom: Date | null; validUntil: Date | null } | { ok: false; error: string } {
  const day = (x: unknown, end: boolean): Date | null | "bad" => {
    if (x === null || x === undefined || x === "") return null;
    if (typeof x !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(x)) return "bad";
    const t = Date.parse(`${x}T${end ? "23:59:59.999" : "00:00:00.000"}Z`);
    return Number.isNaN(t) ? "bad" : new Date(t);
  };
  const validFrom = day(v.validFrom, false);
  const validUntil = day(v.validUntil, true);
  if (validFrom === "bad" || validUntil === "bad") return { ok: false, error: "a validity date is YYYY-MM-DD, or empty" };
  if (validFrom && validUntil && validFrom.getTime() > validUntil.getTime()) return { ok: false, error: "the window ends before it starts" };
  return { ok: true, validFrom, validUntil };
}

// What the crew's prompts carry.

export interface PromptItem extends Lifecycle {
  kind: KnowledgeKind;
  id: string;
  title: string;
  text: string;
}

export interface LeftOut {
  kind: KnowledgeKind;
  id: string;
  title: string;
  why: Exclusion;
}

export interface PromptKnowledge {
  /** The text the prompt carries, one section per item; "" when nothing is readable. */
  text: string;
  included: { kind: KnowledgeKind; id: string; title: string }[];
  /** What the prompt left out, with why: shown to the person, never sent. */
  excluded: LeftOut[];
}

/** The most of one item's text a prompt carries. */
export const MAX_ITEM_CHARS = 6000;

/** What the agents read of a space's knowledge now: the approved items inside their window, layers first, each cut to
 * MAX_ITEM_CHARS; the others are listed as left out with why. */
export function knowledgeForPrompt(items: readonly PromptItem[], now = new Date()): PromptKnowledge {
  const order: Record<KnowledgeKind, number> = { layer: 0, doc: 1, drive: 2, pop: 3 };
  const sorted = [...items].sort((a, b) => order[a.kind] - order[b.kind] || a.title.localeCompare(b.title));
  const included: PromptKnowledge["included"] = [];
  const excluded: LeftOut[] = [];
  const parts: string[] = [];
  for (const it of sorted) {
    const why = exclusionOf(it, now);
    if (why) {
      excluded.push({ kind: it.kind, id: it.id, title: it.title, why });
      continue;
    }
    const body = it.text.trim();
    if (!body) continue;
    included.push({ kind: it.kind, id: it.id, title: it.title });
    parts.push(`### ${it.title}\n${body.length > MAX_ITEM_CHARS ? `${body.slice(0, MAX_ITEM_CHARS)}\n[cut at ${MAX_ITEM_CHARS} characters]` : body}`);
  }
  return { text: parts.join("\n\n"), included, excluded };
}

// The inbox's notices.

export interface Notice {
  kind: KnowledgeKind | "rights";
  id: string;
  title: string;
  space: string;
  /** The day it runs out, YYYY-MM-DD. */
  until: string;
  days: number;
}

/** The items whose window, or whose usage rights, end within NOTICE_DAYS of `now`, the soonest first. */
export function noticesOf(items: readonly { kind: Notice["kind"]; id: string; title: string; space: string; until: Date | string | null; live: boolean }[], now = new Date()): Notice[] {
  const out: Notice[] = [];
  for (const it of items) {
    if (!it.live) continue;
    const days = daysLeft(it.until, now);
    if (days === null) continue;
    out.push({ kind: it.kind, id: it.id, title: it.title, space: it.space, until: new Date(it.until!).toISOString().slice(0, 10), days });
  }
  return out.sort((a, b) => a.days - b.days || a.title.localeCompare(b.title));
}
