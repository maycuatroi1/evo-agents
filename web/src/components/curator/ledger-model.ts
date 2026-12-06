import type { LedgerLine } from "./queries";

export const LEDGER_ACTIONS = [
  "proposed",
  "dropped",
  "accepted",
  "rejected",
  "deferred",
  "planned",
  "built",
  "build_failed",
  "pull_opened",
  "judged",
  "merged",
  "left_open",
  "closed",
  "outcome",
  "skill_release",
  "promoted",
] as const satisfies readonly LedgerLine["action"][];
export const LEDGER_ACTORS = ["curator", "agent", "user"] as const satisfies readonly LedgerLine["actor"][];
export const LEDGER_OUTCOMES = ["keep", "revert", "unclear"] as const satisfies readonly NonNullable<LedgerLine["outcome"]>[];

export type LedgerTone = "success" | "danger" | "attention" | "neutral";
export type FigureChange = "better" | "same" | "worse";

export type TriggerFigure = { key: string; what: string; value: number };
export type OutcomeFigure = TriggerFigure & { after: number; beforeRate: number; afterRate: number; change: FigureChange };

export function ledgerTone(line: Pick<LedgerLine, "action" | "outcome" | "verdict"> & Partial<Pick<LedgerLine, "details">>): LedgerTone {
  const passed = (line.verdict as { passed?: unknown } | null)?.passed;
  switch (line.action) {
    case "merged":
    case "promoted":
      return "success";
    case "skill_release":
      return releaseOf(line.details ?? null)?.published ? "success" : "neutral";
    case "build_failed":
      return "danger";
    case "left_open":
      return "attention";
    case "judged":
      return passed === true ? "success" : "danger";
    case "outcome":
      return line.outcome === "keep" ? "success" : line.outcome === "revert" ? "danger" : "neutral";
    default:
      return "neutral";
  }
}

export function shortSha(sha: string): string {
  return sha.slice(0, 12);
}

function number(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function text(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== "" ? value : null;
}

function metrics(figures: unknown): Record<string, unknown>[] {
  const found = (figures as { metrics?: unknown } | null)?.metrics;
  return Array.isArray(found) ? found.filter((item): item is Record<string, unknown> => typeof item === "object" && item !== null) : [];
}

export function triggerFigures(figures: unknown): { activity: number | null; figures: TriggerFigure[] } {
  const found: TriggerFigure[] = [];
  for (const item of metrics(figures)) {
    const key = text(item.key);
    const value = number(item.value);
    if (key !== null && value !== null) found.push({ key, what: text(item.what) ?? key, value });
  }
  return { activity: number((figures as { activity?: unknown } | null)?.activity), figures: found };
}

const CHANGES: readonly FigureChange[] = ["better", "same", "worse"];

export function outcomeFigures(figures: unknown): {
  before: number | null;
  after: number | null;
  reason: string | null;
  figures: OutcomeFigure[];
} {
  const found: OutcomeFigure[] = [];
  for (const item of metrics(figures)) {
    const key = text(item.key);
    const before = number(item.before);
    const after = number(item.after);
    const change = CHANGES.find((value) => value === item.change);
    if (key === null || before === null || after === null || !change) continue;
    found.push({
      key,
      what: text(item.what) ?? key,
      value: before,
      after,
      beforeRate: number(item.before_rate) ?? 0,
      afterRate: number(item.after_rate) ?? 0,
      change,
    });
  }
  const held = figures as { activity_before?: unknown; activity_after?: unknown; reason?: unknown } | null;
  return {
    before: number(held?.activity_before),
    after: number(held?.activity_after),
    reason: text(held?.reason),
    figures: found,
  };
}

export function isMoney(key: string): boolean {
  return key === "cost_usd";
}

export function revertProposal(line: Pick<LedgerLine, "details">): number | null {
  const found = (line.details as { revert_proposal_id?: unknown } | null)?.revert_proposal_id;
  return typeof found === "number" && Number.isInteger(found) && found > 0 ? found : null;
}

export function safeUrl(url: string | null): string | null {
  return url !== null && url.startsWith("https://") ? url : null;
}

export type Release = {
  kind: "publish" | "republish";
  skill: string;
  published: boolean;
  version: number | null;
  previous: number | null;
  reverted: number | null;
  why: string | null;
};

export function releaseOf(details: unknown): Release | null {
  const found = details as Record<string, unknown> | null;
  if (typeof found !== "object" || found === null) return null;
  const kind = found.kind === "republish" ? "republish" : found.kind === "publish" ? "publish" : null;
  const skill = text(found.skill);
  if (kind === null || skill === null) return null;
  return {
    kind,
    skill,
    published: found.published === true,
    version: number(found.version),
    previous: number(found.previous),
    reverted: number(found.reverted),
    why: text(found.why),
  };
}

export function replayOf(line: Pick<LedgerLine, "action" | "details" | "figures">): unknown {
  const from = line.action === "merged" ? line.details : line.action === "outcome" ? line.figures : null;
  const found = (from as { replay?: unknown } | null)?.replay;
  return typeof found === "object" && found !== null ? found : null;
}
