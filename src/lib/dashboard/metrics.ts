// The executive dashboard: four metrics of a brand space, each this week against the baseline of the space's first
// week (the seven days from its first campaign), a table per specialist team, the readiness of the services the
// workspace depends on, and the hub's DLP block counts. Everything is computed from rows the workspace keeps.

const DAY = 86_400_000;
const WEEK = 7 * DAY;

export interface CampaignFact {
  id: string;
  createdAt: Date;
  team: string | null;
  /** When its first deliverable version was made; null before one. */
  firstVersionAt: Date | null;
  /** How its first sign-off round ended; null while it is open or before one. */
  firstRound: "approved" | "returned" | null;
  /** When it was approved at every level, and the formats it delivered then. */
  approvedAt: Date | null;
  approvedFormats: string[];
  usedTemplate: boolean;
  /** Rounds of the sign-off that asked for changes; undefined before any signature. */
  rounds?: number;
  /** Deliverable versions made. */
  concepts?: number;
  /** The claims of its IMC plan, and how many rest on a source; undefined without a plan. */
  claims?: { total: number; sourced: number };
}

export interface Window {
  from: Date;
  to: Date;
}

export function windows(facts: CampaignFact[], now: Date): { baseline: Window; current: Window } | null {
  if (facts.length === 0) return null;
  const start = new Date(Math.min(...facts.map((f) => f.createdAt.getTime())));
  return {
    baseline: { from: start, to: new Date(start.getTime() + WEEK) },
    current: { from: new Date(now.getTime() - WEEK), to: now },
  };
}

const inside = (d: Date | null, w: Window) => d !== null && d >= w.from && d < w.to;

function median(xs: number[]): number | null {
  if (xs.length === 0) return null;
  const s = [...xs].sort((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 ? s[mid]! : (s[mid - 1]! + s[mid]!) / 2;
}

const round = (n: number | null, places = 1) => (n === null ? null : Math.round(n * 10 ** places) / 10 ** places);

export function hoursToFirstConcept(facts: CampaignFact[], w: Window): number | null {
  return round(
    median(
      facts
        .filter((f) => inside(f.createdAt, w) && f.firstVersionAt)
        .map((f) => (f.firstVersionAt!.getTime() - f.createdAt.getTime()) / 3_600_000),
    ),
  );
}

export function firstRoundApprovalRate(facts: CampaignFact[], w: Window): number | null {
  const decided = facts.filter((f) => inside(f.createdAt, w) && f.firstRound !== null);
  if (decided.length === 0) return null;
  return round(decided.filter((f) => f.firstRound === "approved").length / decided.length, 3);
}

export function templateReuseRate(facts: CampaignFact[], w: Window): number | null {
  const made = facts.filter((f) => inside(f.createdAt, w));
  if (made.length === 0) return null;
  return round(made.filter((f) => f.usedTemplate).length / made.length, 3);
}

/** What the deliverables approved in the window would have cost from an outside agency, by the preset's unit costs. */
export function outsourcingSaving(facts: CampaignFact[], w: Window, unitCosts: Record<string, number>): number {
  return facts
    .filter((f) => inside(f.approvedAt, w))
    .reduce((sum, f) => sum + f.approvedFormats.reduce((s, fmt) => s + (unitCosts[fmt] ?? 0), 0), 0);
}

export interface Metric {
  key: "time_to_concept" | "first_round_approval" | "template_reuse" | "outsourcing_saving";
  label: string;
  unit: "hours" | "ratio" | "currency";
  baseline: number | null;
  current: number | null;
  /** current minus baseline; null when either is missing. */
  delta: number | null;
  /** Whether the change is the good direction for this metric; null without a delta or with none. */
  improved: boolean | null;
}

function metric(key: Metric["key"], label: string, unit: Metric["unit"], lowerIsBetter: boolean, baseline: number | null, current: number | null): Metric {
  const delta = baseline === null || current === null ? null : round(current - baseline, unit === "ratio" ? 3 : 1);
  const improved = delta === null || delta === 0 ? null : lowerIsBetter ? delta < 0 : delta > 0;
  return { key, label, unit, baseline, current, delta, improved };
}

export function executiveMetrics(facts: CampaignFact[], now: Date, unitCosts: Record<string, number>): Metric[] {
  const ws = windows(facts, now);
  const b = ws?.baseline;
  const c = ws?.current;
  const at = <T,>(w: Window | undefined, f: (w: Window) => T) => (w ? f(w) : null);
  return [
    metric("time_to_concept", "Time to first concept", "hours", true, at(b, (w) => hoursToFirstConcept(facts, w)), at(c, (w) => hoursToFirstConcept(facts, w))),
    metric("first_round_approval", "First-round approval", "ratio", false, at(b, (w) => firstRoundApprovalRate(facts, w)), at(c, (w) => firstRoundApprovalRate(facts, w))),
    metric("template_reuse", "P.O.P template reuse", "ratio", false, at(b, (w) => templateReuseRate(facts, w)), at(c, (w) => templateReuseRate(facts, w))),
    metric("outsourcing_saving", "Outsourcing saved (estimate)", "currency", false, at(b, (w) => outsourcingSaving(facts, w, unitCosts)), at(c, (w) => outsourcingSaving(facts, w, unitCosts))),
  ];
}

export interface TeamRow {
  team: string;
  campaigns: number;
  hoursToFirstConcept: number | null;
  firstRoundApproval: number | null;
  templateReuse: number | null;
}

/** Each team's figures over every campaign, the teams of the preset first in their order, then the rest. */
export function teamPerformance(facts: CampaignFact[], teams: string[]): TeamRow[] {
  const all: Window = { from: new Date(0), to: new Date(8.64e15) };
  const names = [...teams, ...new Set(facts.map((f) => f.team ?? "unassigned").filter((t) => !teams.includes(t)))];
  return names.map((team) => {
    const mine = facts.filter((f) => (f.team ?? "unassigned") === team);
    return {
      team,
      campaigns: mine.length,
      hoursToFirstConcept: hoursToFirstConcept(mine, all),
      firstRoundApproval: firstRoundApprovalRate(mine, all),
      templateReuse: templateReuseRate(mine, all),
    };
  });
}

export interface Probe {
  name: string;
  ok: boolean;
  ms: number | null;
  detail?: string;
}

/** Readiness against the SLA: ready when every probe answers, with the share that does. */
export function slaReadiness(probes: Probe[]) {
  const up = probes.filter((p) => p.ok).length;
  return { ready: probes.length > 0 && up === probes.length, share: probes.length ? up / probes.length : 0, probes };
}

export interface DlpCount {
  kind: string;
  surface: string;
  action: "redacted" | "blocked";
  count: number;
}

/** The hub's DLP counts of the project: the blocks by rule kind, their total, and the redactions' total. */
export function dlpBlocks(counts: DlpCount[]) {
  const byKind: Record<string, number> = {};
  let blocked = 0;
  let redacted = 0;
  for (const c of counts) {
    if (c.action === "blocked") {
      byKind[c.kind] = (byKind[c.kind] ?? 0) + c.count;
      blocked += c.count;
    } else redacted += c.count;
  }
  return { blocked, redacted, byKind };
}
