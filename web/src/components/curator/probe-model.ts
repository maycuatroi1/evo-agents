import type { Probe, ProbeFix, ProbeStatus, ProbeWeek, ProbeWeekly, ProbeWeekResult } from "./probe-queries";

export const FLAGGED = ["recurring", "not_reproduced", "stale", "unmeasured"] as const satisfies readonly ProbeStatus[];
export type FlaggedStatus = (typeof FLAGGED)[number];

export function isFlagged(status: ProbeStatus): status is FlaggedStatus {
  return status !== "holds";
}

export function flaggedCounts(week: ProbeWeek): { status: FlaggedStatus; count: number }[] {
  return FLAGGED.map((status) => ({ status, count: week.totals[status] })).filter((item) => item.count > 0);
}

export function armsAtChange(week: ProbeWeek): number {
  return week.probes.filter((item) => item.arms_at === "change").length;
}

export function flaggedTotal(week: ProbeWeek): number {
  return FLAGGED.reduce((sum, status) => sum + week.totals[status], 0);
}

export function reportShown(report: ProbeWeekly): boolean {
  return (
    report.budget_usd !== null ||
    report.weeks.some((week) => week.probes.length > 0) ||
    report.unprobed.length > 0 ||
    report.fixes.length > 0
  );
}

export function weeksOfProbe(report: ProbeWeekly, probe: number): { week: ProbeWeek; results: ProbeWeekResult[] }[] {
  return report.weeks
    .map((week) => ({ week, results: week.probes.filter((item) => item.probe_id === probe) }))
    .filter((item) => item.results.length > 0);
}

export function fixesOf(report: ProbeWeekly, change: number | null): ProbeFix[] {
  return change === null ? [] : report.fixes.filter((fix) => fix.change_id === change);
}

export function taskLine(task: string, max = 120): string {
  const line = task.trim().split("\n", 1)[0]?.trim() ?? "";
  return line.length > max ? `${line.slice(0, max - 1).trimEnd()}…` : line;
}

export function probesById(probes: readonly Probe[]): Map<number, Probe> {
  return new Map(probes.map((probe) => [probe.id, probe]));
}
