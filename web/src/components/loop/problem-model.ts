import { PROBLEM_STATUSES, type ProblemAggregate, type ProblemMetric, type ProblemStatus, type ProjectProblem } from "@/lib/problem-queries";
import { DEFAULT_WINDOW_DAYS, LOGIN_NAME, PROBLEM_LIMITS, type ProblemWrite } from "@/lib/problem-writes";
import { MAX_SIGNALS, type Signal, type SignalsFilter } from "@/lib/signal-queries";

export function isProblemStatus(value: string | null): value is ProblemStatus {
  return value !== null && (PROBLEM_STATUSES as readonly string[]).includes(value);
}

export function readStatusFilter(params: { get: (name: string) => string | null }): ProblemStatus | null {
  const status = params.get("status");
  return isProblemStatus(status) ? status : null;
}

export function byStatusThenRank<T extends Pick<ProjectProblem, "status" | "rank" | "number">>(problems: readonly T[]): T[] {
  const order = (status: ProblemStatus) => PROBLEM_STATUSES.indexOf(status);
  return [...problems].sort((a, b) => order(a.status) - order(b.status) || a.rank - b.rank || a.number - b.number);
}

export function statusCounts(problems: readonly Pick<ProjectProblem, "status">[]): Record<ProblemStatus, number> {
  const counts: Record<ProblemStatus, number> = { open: 0, solved: 0, dropped: 0 };
  for (const problem of problems) counts[problem.status] += 1;
  return counts;
}

// The metric

export function windowOf(metric: Pick<ProblemMetric, "window_days">): number {
  return metric.window_days ?? DEFAULT_WINDOW_DAYS;
}

export function metricFilter(metric: ProblemMetric, now: number): SignalsFilter {
  const minute = 60_000;
  const since = new Date(Math.floor(now / minute) * minute - windowOf(metric) * 24 * 3600 * 1000).toISOString();
  return { key: metric.key, tenant: metric.tenant ?? null, since, limit: MAX_SIGNALS };
}

export type MetricPoint = { id: number; at: number; time: string; value: number };

export function metricPoints(signals: readonly Signal[], metric: ProblemMetric, now: number): MetricPoint[] {
  const start = now - windowOf(metric) * 24 * 3600 * 1000;
  return signals
    .filter((signal) => signal.value !== null && Date.parse(signal.measured_at) > start && (!metric.tenant || signal.tenant === metric.tenant))
    .map((signal) => ({ id: signal.id, at: Date.parse(signal.measured_at), time: signal.measured_at, value: signal.value as number }))
    .sort((a, b) => a.at - b.at || a.id - b.id);
}

export function aggregateOf(points: readonly MetricPoint[], aggregate: ProblemAggregate): number | null {
  if (aggregate === "count") return points.length === 0 ? null : points.length;
  if (points.length === 0) return null;
  const values = points.map((point) => point.value);
  switch (aggregate) {
    case "last":
      return points[points.length - 1].value;
    case "sum":
      return values.reduce((sum, value) => sum + value, 0);
    case "mean":
      return values.reduce((sum, value) => sum + value, 0) / values.length;
    case "p50":
    case "p90": {
      const sorted = [...values].sort((a, b) => a - b);
      const share = aggregate === "p50" ? 0.5 : 0.9;
      return sorted[Math.max(0, Math.ceil(share * sorted.length) - 1)];
    }
  }
}

// The form

export type ProblemForm = {
  statement: string;
  who: string;
  when: string;
  workaround: string;
  metricKey: string;
  aggregate: ProblemAggregate;
  windowDays: string;
  tenant: string;
  rank: string;
  owner: string;
  note: string;
};

export type ProblemField = "statement" | "who" | "when" | "workaround" | "windowDays" | "tenant" | "rank" | "owner";

export const EMPTY_PROBLEM: ProblemForm = {
  statement: "",
  who: "",
  when: "",
  workaround: "",
  metricKey: "",
  aggregate: "mean",
  windowDays: "",
  tenant: "",
  rank: "",
  owner: "",
  note: "",
};

export function formOf(problem: ProjectProblem): ProblemForm {
  return {
    statement: problem.statement,
    who: problem.who,
    when: problem.when,
    workaround: problem.workaround,
    metricKey: problem.metric?.key ?? "",
    aggregate: problem.metric?.aggregate ?? "mean",
    windowDays: problem.metric?.window_days ? String(problem.metric.window_days) : "",
    tenant: problem.metric?.tenant ?? "",
    rank: String(problem.rank),
    owner: problem.owner,
    note: "",
  };
}

function wholeIn(text: string, low: number, high: number): boolean {
  return /^\d+$/.test(text) && Number(text) >= low && Number(text) <= high;
}

export function formProblems(form: ProblemForm): ProblemField[] {
  const wrong: ProblemField[] = [];
  for (const field of ["statement", "who", "when", "workaround"] as const) if (!form[field].trim()) wrong.push(field);
  if (form.metricKey && form.windowDays.trim() && !wholeIn(form.windowDays.trim(), 1, PROBLEM_LIMITS.windowDays)) wrong.push("windowDays");
  if (form.metricKey && form.tenant.trim().length > PROBLEM_LIMITS.tenant) wrong.push("tenant");
  if (form.rank.trim() && !wholeIn(form.rank.trim(), 1, PROBLEM_LIMITS.rank)) wrong.push("rank");
  if (form.owner.trim() && !LOGIN_NAME.test(form.owner.trim())) wrong.push("owner");
  return wrong;
}

export function writeOf(form: ProblemForm, held: ProjectProblem | null): ProblemWrite {
  const metric: ProblemMetric | null = form.metricKey
    ? {
        key: form.metricKey,
        aggregate: form.aggregate,
        window_days: form.windowDays.trim() ? Number(form.windowDays.trim()) : null,
        tenant: form.tenant.trim() || null,
      }
    : null;
  return {
    statement: form.statement.trim(),
    who: form.who.trim(),
    when: form.when.trim(),
    workaround: form.workaround.trim(),
    metric,
    rank: form.rank.trim() ? Number(form.rank.trim()) : null,
    owner: form.owner.trim() || null,
    status: held?.status ?? "open",
    close_reason: held?.close_reason ?? null,
    note: form.note.trim() || null,
    if_revision: held ? held.revision : 0,
  };
}

export const REVISION_FIELDS = ["statement", "who", "when", "workaround", "metric", "rank", "owner", "status", "close_reason"] as const;
export type RevisionField = (typeof REVISION_FIELDS)[number];

export function isRevisionField(value: string): value is RevisionField {
  return (REVISION_FIELDS as readonly string[]).includes(value);
}
