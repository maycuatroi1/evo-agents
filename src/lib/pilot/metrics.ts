// The Pilot screen's figures: the measures of a pilot over a group of brand spaces and a date range, each against the
// target the admin set and, where the old process had one, its baseline. Pure and browser-safe. The figures the
// executive dashboard already computes (time to first concept, first-round approval, template reuse) come from there;
// this file adds what only a pilot asks for.

import { csv, periodEnd, periodStart, type Period } from "../budgets/model";
import { firstRoundApprovalRate, hoursToFirstConcept, templateReuseRate, type CampaignFact, type Window } from "../dashboard/metrics";

export const PILOT_METRICS = [
  { key: "time_to_concept", unit: "hours", better: "lower" },
  { key: "first_round_approval", unit: "ratio", better: "higher" },
  { key: "revision_rounds", unit: "count", better: "lower" },
  { key: "concepts_per_brief", unit: "count", better: "higher" },
  { key: "template_reuse", unit: "ratio", better: "higher" },
  { key: "source_coverage", unit: "ratio", better: "higher" },
  { key: "dlp_blocks", unit: "count", better: "lower" },
  { key: "ai_cost_vs_ceiling", unit: "ratio", better: "lower" },
  { key: "cost_vs_outsourcing", unit: "ratio", better: "lower" },
  { key: "satisfaction", unit: "score", better: "higher" },
] as const;

export type PilotMetricKey = (typeof PILOT_METRICS)[number]["key"];
export type PilotUnit = (typeof PILOT_METRICS)[number]["unit"];

export const isPilotMetric = (k: string): k is PilotMetricKey => PILOT_METRICS.some((m) => m.key === k);

/** What the old process achieved, as the admin typed it. Kept in the database with the pilot. */
export interface PilotBaseline {
  /** Hours from brief to the first concept. */
  timeToConceptHours: number | null;
  /** Revision rounds per campaign. */
  revisionRounds: number | null;
  /** Concepts per brief. */
  conceptsPerBrief: number | null;
  /** The outsourcing price of one deliverable, by format. */
  outsourcePrice: Record<string, number>;
  /** The currency of those prices, and how many of it one US dollar buys: AI cost is in USD. */
  currency: string;
  usdRate: number | null;
}

export const BLANK_BASELINE: PilotBaseline = { timeToConceptHours: null, revisionRounds: null, conceptsPerBrief: null, outsourcePrice: {}, currency: "", usdRate: null };

/** The goal of each measure: at most it for a lower-is-better measure, at least it for a higher-is-better one. */
export type PilotTargets = Partial<Record<PilotMetricKey, number>>;

/** What a pilot's figures read besides the campaigns: counts and sums the store gathers for the window. */
export interface PilotSignals {
  /** Connector calls the DLP blocked in the window. */
  dlpBlocked: number;
  /** AI spend in USD in the window: connector calls and hub runs. */
  aiCostUsd: number;
  /** The Budgets ceiling for the window in USD; null when none is set. */
  ceilingUsd: number | null;
  /** The scores (1 to 5) signers gave their sign-offs in the window. */
  ratings: number[];
}

export type PilotStatus = "met" | "missed" | "no_data" | "no_target";

export interface PilotFigure {
  key: PilotMetricKey;
  unit: PilotUnit;
  better: "lower" | "higher";
  baseline: number | null;
  value: number | null;
  target: number | null;
  status: PilotStatus;
}

const round = (n: number, places = 2) => Math.round(n * 10 ** places) / 10 ** places;
const mean = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);
const made = (facts: CampaignFact[], w: Window) => facts.filter((f) => f.createdAt >= w.from && f.createdAt < w.to);

/** Revision rounds a campaign took, averaged over the campaigns of the window whose sign-off began. */
export function revisionRounds(facts: CampaignFact[], w: Window): number | null {
  const m = mean(made(facts, w).flatMap((f) => (f.rounds === undefined ? [] : [f.rounds])));
  return m === null ? null : round(m, 1);
}

/** Deliverable versions made per campaign, averaged over the campaigns of the window that have one. */
export function conceptsPerBrief(facts: CampaignFact[], w: Window): number | null {
  const m = mean(made(facts, w).flatMap((f) => (f.concepts ? [f.concepts] : [])));
  return m === null ? null : round(m, 1);
}

/** The share of the market and competitor claims of the IMC plans that rest on a source; null with no plan. */
export function sourceCoverage(facts: CampaignFact[], w: Window): number | null {
  const claims = made(facts, w).flatMap((f) => (f.claims ? [f.claims] : []));
  const total = claims.reduce((s, c) => s + c.total, 0);
  return total === 0 ? null : round(claims.reduce((s, c) => s + c.sourced, 0) / total, 3);
}

/** The deliverables approved in the window and what an outside agency would have charged for them, by format. */
export function approvedDeliverables(facts: CampaignFact[], w: Window, prices: Record<string, number>): { count: number; outsourced: number } {
  let count = 0;
  let outsourced = 0;
  for (const f of facts) {
    if (!f.approvedAt || f.approvedAt < w.from || f.approvedAt >= w.to) continue;
    for (const fmt of f.approvedFormats) {
      count += 1;
      outsourced += prices[fmt] ?? 0;
    }
  }
  return { count, outsourced };
}

/** AI cost of one approved deliverable against the outsourcing price of the same, as a share: 0.1 is a tenth. Null
 * without an approved deliverable, an exchange rate or a price. */
export function costVsOutsourcing(facts: CampaignFact[], w: Window, baseline: PilotBaseline, aiCostUsd: number): number | null {
  const { count, outsourced } = approvedDeliverables(facts, w, baseline.outsourcePrice);
  if (count === 0 || outsourced <= 0 || !baseline.usdRate || baseline.usdRate <= 0) return null;
  return round((aiCostUsd * baseline.usdRate) / outsourced, 3);
}

/** The ceiling of a window: each budget's limit once for every period of its kind the window touches. */
export function ceilingFor(budgets: { limitUsd: number; period: Period }[], w: Window): number | null {
  if (budgets.length === 0) return null;
  let total = 0;
  for (const b of budgets) {
    let n = 0;
    for (let at = periodStart(b.period, w.from); at < w.to; at = periodEnd(b.period, at)) n += 1;
    total += b.limitUsd * Math.max(1, n);
  }
  return total;
}

function judge(better: "lower" | "higher", value: number | null, target: number | null): PilotStatus {
  if (target === null) return "no_target";
  if (value === null) return "no_data";
  return (better === "lower" ? value <= target : value >= target) ? "met" : "missed";
}

/** The target the AI cost takes when the admin sets none: the ceiling itself. */
const DEFAULT_TARGETS: PilotTargets = { ai_cost_vs_ceiling: 1 };

export function pilotFigures(facts: CampaignFact[], w: Window, baseline: PilotBaseline, targets: PilotTargets, s: PilotSignals): PilotFigure[] {
  const values: Record<PilotMetricKey, number | null> = {
    time_to_concept: hoursToFirstConcept(facts, w),
    first_round_approval: firstRoundApprovalRate(facts, w),
    revision_rounds: revisionRounds(facts, w),
    concepts_per_brief: conceptsPerBrief(facts, w),
    template_reuse: templateReuseRate(facts, w),
    source_coverage: sourceCoverage(facts, w),
    dlp_blocks: s.dlpBlocked,
    ai_cost_vs_ceiling: s.ceilingUsd && s.ceilingUsd > 0 ? round(s.aiCostUsd / s.ceilingUsd, 3) : null,
    cost_vs_outsourcing: costVsOutsourcing(facts, w, baseline, s.aiCostUsd),
    satisfaction: s.ratings.length ? round(mean(s.ratings)!, 2) : null,
  };
  const baselines: Partial<Record<PilotMetricKey, number | null>> = {
    time_to_concept: baseline.timeToConceptHours,
    revision_rounds: baseline.revisionRounds,
    concepts_per_brief: baseline.conceptsPerBrief,
    cost_vs_outsourcing: Object.keys(baseline.outsourcePrice).length ? 1 : null,
  };
  return PILOT_METRICS.map((m) => {
    const target = targets[m.key] ?? DEFAULT_TARGETS[m.key] ?? null;
    const value = values[m.key];
    return { key: m.key, unit: m.unit, better: m.better, baseline: baselines[m.key] ?? null, value, target, status: judge(m.better, value, target) };
  });
}

export interface PilotReport {
  pilot: { id: string; name: string };
  spaces: string[];
  from: string;
  to: string;
  campaigns: number;
  approvedDeliverables: number;
  aiCostUsd: number;
  ceilingUsd: number | null;
  currency: string;
  figures: PilotFigure[];
  met: number;
  measured: number;
}

export function summarize(figures: PilotFigure[]): { met: number; measured: number } {
  const judged = figures.filter((f) => f.status === "met" || f.status === "missed");
  return { met: judged.filter((f) => f.status === "met").length, measured: judged.length };
}

/** The report as CSV: a row per measure, with its baseline, value, target and whether it is met. Header cells are the
 * measure keys, so the file reads the same in either language. */
export function pilotCsv(report: PilotReport): string {
  const cell = (n: number | null) => (n === null ? "" : String(n));
  return csv(
    ["measure", "unit", "better", "baseline", "value", "target", "status"],
    report.figures.map((f) => [f.key, f.unit, f.better, cell(f.baseline), cell(f.value), cell(f.target), f.status]),
  );
}
