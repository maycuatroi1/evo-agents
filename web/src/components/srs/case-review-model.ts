import { diffWords, MIN_SHARED, sharedShare, type WordPart } from "@/lib/word-diff";

import type { SrsDocument, SrsFinding, SrsItem, SrsReviewRun, SrsUseCase, SrsVersion } from "./api";
import { rulesOf, stepsOf } from "./content-model";
import { FINDING_LEVEL_ORDER, isDeciding, reviewHolds } from "./findings-model";
import type { ItemLinks } from "./item-body";
import type { ReviewBlock } from "./model";

export type CaseView = {
  project: string;
  slug: string;
  latest: SrsDocument;
  version: SrsVersion;
  items: SrsItem[];
  item: SrsItem | null;
  approved: number | null;
  compared: boolean;
  baseItems: SrsItem[];
  base: SrsItem | null;
  useCase: SrsUseCase | null;
  links: ItemLinks;
};

export function shownCase(view: Pick<CaseView, "item" | "base" | "items" | "baseItems">): { item: SrsItem; items: SrsItem[] } | null {
  if (view.item) return { item: view.item, items: view.items };
  return view.base ? { item: view.base, items: view.baseItems } : null;
}

export const CASE_FIELDS = [
  { key: "actor", from: ["actor"] },
  { key: "intent", from: ["intent", "objective"] },
  { key: "context", from: ["context"] },
  { key: "trigger", from: ["trigger"] },
  { key: "pre_condition", from: ["pre_condition"] },
  { key: "expectation", from: ["expectation", "post_condition"] },
] as const;
export type CaseField = (typeof CASE_FIELDS)[number]["key"];

export type Change = "same" | "added" | "changed" | "removed";

function fieldText(item: SrsItem | null, from: readonly string[]): string | null {
  if (!item) return null;
  for (const name of from) {
    const value = item.fields[name];
    if (typeof value === "string" && value.trim()) return value.trim();
    if (typeof value === "number") return String(value);
  }
  return null;
}

const same = (a: string | null, b: string | null) => (a ?? "").replace(/\s+/g, " ").trim() === (b ?? "").replace(/\s+/g, " ").trim();

export type FieldRow = { key: CaseField; before: string | null; after: string | null; change: Change };

export function fieldRows(before: SrsItem | null, after: SrsItem | null): FieldRow[] {
  const compared = before !== null && after !== null;
  return CASE_FIELDS.flatMap(({ key, from }) => {
    const old = fieldText(before, from);
    const now = fieldText(after, from);
    if (old === null && now === null) return [];
    const change: Change = !compared || same(old, now) ? "same" : old === null ? "added" : now === null ? "removed" : "changed";
    return [{ key, before: compared ? old : null, after: after ? now : old, change }];
  });
}

export const REWRITE_MIN_CHARS = 200;
export const REWRITE_SHARED = 0.7;
export const REWRITE_RUNS = 8;

export function fieldView(before: string, after: string): { kind: "words"; parts: WordPart[] } | { kind: "rewritten" } {
  const parts = fieldParts(before, after);
  if (before.length + after.length <= REWRITE_MIN_CHARS) return { kind: "words", parts };
  const runs = parts.filter((part) => part.kind !== "same").length;
  return sharedShare(parts) >= REWRITE_SHARED && runs <= REWRITE_RUNS ? { kind: "words", parts } : { kind: "rewritten" };
}

export function fieldParts(before: string, after: string): WordPart[] {
  const parts = diffWords(before, after);
  if (parts && sharedShare(parts) >= MIN_SHARED) return parts;
  return [
    ...(before ? [{ kind: "del" as const, text: before }] : []),
    ...(after ? [{ kind: "add" as const, text: after }] : []),
  ];
}

export type RuleRow = { rule: SrsItem; change: Change };

const ruleText = (rule: SrsItem) => JSON.stringify([rule.code, rule.title.trim(), rule.body.trim(), rule.fields.steps ?? null]);

export function ruleRows(
  beforeItems: readonly SrsItem[],
  before: SrsItem | null,
  afterItems: readonly SrsItem[],
  after: SrsItem | null,
): { rows: RuleRow[]; removed: SrsItem[] } {
  const old = before ? rulesOf(beforeItems, before) : [];
  const now = after ? rulesOf(afterItems, after) : [];
  if (!before || !after) return { rows: (after ? now : old).map((rule) => ({ rule, change: "same" })), removed: [] };
  const byKey = new Map(old.map((rule) => [rule.key, rule]));
  const kept = new Set(now.map((rule) => rule.key));
  return {
    rows: now.map((rule) => {
      const was = byKey.get(rule.key);
      return { rule, change: !was ? "added" : ruleText(was) === ruleText(rule) ? "same" : "changed" };
    }),
    removed: old.filter((rule) => !kept.has(rule.key)),
  };
}

export function stepsChanged(before: SrsItem | null, after: SrsItem | null): boolean {
  if (!before || !after) return false;
  return JSON.stringify(stepsOf(before).rows) !== JSON.stringify(stepsOf(after).rows);
}

export function keysUnder(items: readonly SrsItem[], key: string): Set<string> {
  const keys = new Set([key]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const item of items) {
      if (item.parent !== null && keys.has(item.parent) && !keys.has(item.key)) {
        keys.add(item.key);
        grew = true;
      }
    }
  }
  return keys;
}

export type CaseFindings = { decide: SrsFinding[]; advice: SrsFinding[]; elsewhere: SrsFinding[] };

export function caseFindings(findings: readonly SrsFinding[], keys: ReadonlySet<string>): CaseFindings {
  const open = findings.filter((finding) => finding.status === "open").sort((a, b) => a.id - b.id);
  const about = (finding: SrsFinding) => finding.item !== null && keys.has(finding.item);
  return {
    decide: open.filter((finding) => about(finding) && isDeciding(finding)),
    advice: open
      .filter((finding) => about(finding) && !isDeciding(finding))
      .sort((a, b) => FINDING_LEVEL_ORDER[a.level] - FINDING_LEVEL_ORDER[b.level] || a.id - b.id),
    elsewhere: open.filter((finding) => finding.item === null && isDeciding(finding)),
  };
}

export type ApproveGate = { kind: "ba" } | { kind: "findings"; here: number; elsewhere: number } | null;

export function approveGate(run: SrsReviewRun | null, findings: CaseFindings | null, waitForBa = true): ApproveGate {
  if (!waitForBa) return null; // the project's config makes @ba advice: nothing of it holds the decision
  if (reviewHolds(run)) return { kind: "ba" };
  const here = findings?.decide.length ?? 0;
  const elsewhere = findings?.elsewhere.length ?? 0;
  return here + elsewhere > 0 ? { kind: "findings", here, elsewhere } : null;
}

export type CaseAccessKind = "review" | "waiting" | "reader" | "author" | "owner" | "closed" | "unchanged";

export function caseAccess({
  signedIn,
  block,
  configPending,
  toReview,
}: {
  signedIn: boolean;
  block: ReviewBlock | null;
  configPending: boolean;
  toReview: boolean;
}): CaseAccessKind {
  if (!signedIn) return "waiting";
  if (block === "reader") return "reader";
  if (block === "not_in_review") return "closed";
  // An author waits for the config before being told they cannot review: self_approval may let them.
  if (block === "author") return configPending ? "waiting" : "author";
  if (block === "owner") return "owner";
  return toReview ? "review" : "unchanged";
}

export function optionKey(index: number): string {
  return "ABCD"[index] ?? String(index + 1);
}
