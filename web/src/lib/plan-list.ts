import { PLAN_ID, type PlanSummary } from "@/lib/plans";

export const PLAN_VIEWS = ["open", "completed"] as const;
export type PlanListView = (typeof PLAN_VIEWS)[number];
export const PLAN_GROUPS = ["none", "problem", "owner", "repo"] as const;
export type PlanGroupBy = (typeof PLAN_GROUPS)[number];
export const PLAN_SORTS = ["updated", "progress", "name"] as const;
export type PlanSort = (typeof PLAN_SORTS)[number];

export type PlanListFilters = {
  view: PlanListView;
  q: string;
  owner: string | null;
  problem: string | null;
  goal: string | null;
  repo: string | null;
  group: PlanGroupBy;
  sort: PlanSort;
  plan: string | null;
};

export const DEFAULT_FILTERS: PlanListFilters = {
  view: "open",
  q: "",
  owner: null,
  problem: null,
  goal: null,
  repo: null,
  group: "none",
  sort: "updated",
  plan: null,
};

const MAX_QUERY = 200;
const MAX_VALUE = 200;

function oneOf<T extends string>(values: readonly T[], value: string | null, fallback: T): T {
  return value !== null && (values as readonly string[]).includes(value) ? (value as T) : fallback;
}

function value(params: URLSearchParams, name: string): string | null {
  const raw = (params.get(name) ?? "").trim();
  return raw ? raw.slice(0, MAX_VALUE) : null;
}

export function readFilters(params: URLSearchParams): PlanListFilters {
  const plan = (params.get("plan") ?? "").trim();
  return {
    view: oneOf(PLAN_VIEWS, params.get("view"), DEFAULT_FILTERS.view),
    q: (params.get("q") ?? "").trim().slice(0, MAX_QUERY),
    owner: value(params, "owner"),
    problem: value(params, "problem"),
    goal: value(params, "goal"),
    repo: value(params, "repo"),
    group: oneOf(PLAN_GROUPS, params.get("group"), DEFAULT_FILTERS.group),
    sort: oneOf(PLAN_SORTS, params.get("sort"), DEFAULT_FILTERS.sort),
    plan: PLAN_ID.test(plan) ? plan : null,
  };
}

export function writeFilters(filters: PlanListFilters): string {
  const params = new URLSearchParams();
  for (const name of ["view", "q", "owner", "problem", "goal", "repo", "group", "sort", "plan"] as const) {
    const current = filters[name];
    if (current && current !== DEFAULT_FILTERS[name]) params.set(name, current);
  }
  const text = params.toString();
  return text ? `?${text}` : "";
}

export function activeFilters(filters: PlanListFilters): number {
  return [filters.owner, filters.problem, filters.goal, filters.repo].filter(Boolean).length;
}

const NAME_LENGTH = 120;

export function firstSentence(goal: string | null | undefined): string | null {
  const line = (goal ?? "").replace(/\s+/g, " ").trim();
  if (!line) return null;
  const end = line.search(/[.!?](\s|$)/);
  const sentence = end >= 0 ? line.slice(0, end + 1) : line;
  return sentence.length > NAME_LENGTH ? `${sentence.slice(0, NAME_LENGTH - 1).trimEnd()}…` : sentence;
}

export function planName(plan: Pick<PlanSummary, "plan_id" | "title" | "goal">): string {
  return plan.title?.trim() || firstSentence(plan.goal) || plan.plan_id;
}

export function planFinished(plan: Pick<PlanSummary, "steps_total" | "steps_done">): boolean {
  return plan.steps_total > 0 && plan.steps_done >= plan.steps_total;
}

export function canCloseAll(plans: readonly Pick<PlanSummary, "area" | "steps_total" | "steps_done">[]): boolean {
  return plans.length > 0 && plans.every((plan) => plan.area === "active" && planFinished(plan));
}

export const PEEK_RUNS = 6;

export const STRIP_STATUSES = ["done", "in_progress", "blocked", "pending", "descoped", "other"] as const;
export type StripStatus = (typeof STRIP_STATUSES)[number];

export function stripStatus(status: string | null | undefined): StripStatus {
  if (status === null || status === undefined || status === "") return "pending";
  return (STRIP_STATUSES as readonly string[]).includes(status) ? (status as StripStatus) : "other";
}

export function currentPosition(plan: Pick<PlanSummary, "steps" | "current_step">): number | null {
  const key = plan.current_step?.key;
  if (key === undefined) return null;
  const index = (plan.steps ?? []).findIndex((step) => step.key === key);
  return index >= 0 ? index + 1 : null;
}

export function matchesQuery(plan: Pick<PlanSummary, "plan_id" | "title" | "goal">, query: string): boolean {
  const needle = query.trim().toLocaleLowerCase("vi");
  if (!needle) return true;
  return [plan.plan_id, plan.title ?? "", plan.goal ?? ""].some((text) => text.toLocaleLowerCase("vi").includes(needle));
}

export function filterPlans(plans: readonly PlanSummary[], filters: PlanListFilters, goalPlans: ReadonlySet<string> = new Set()): PlanSummary[] {
  const area = filters.view === "open" ? "active" : "completed";
  return plans.filter(
    (plan) =>
      plan.area === area &&
      matchesQuery(plan, filters.q) &&
      (filters.owner === null || plan.updated_by === filters.owner) &&
      (filters.problem === null || (plan.problems ?? []).includes(filters.problem)) &&
      (filters.goal === null || goalPlans.has(plan.plan_id)) &&
      (filters.repo === null || (plan.repos ?? []).includes(filters.repo)),
  );
}

function progress(plan: PlanSummary): number {
  return plan.steps_total > 0 ? plan.steps_done / plan.steps_total : 0;
}

const byUpdated = (a: PlanSummary, b: PlanSummary) => Date.parse(b.updated_at) - Date.parse(a.updated_at);
const byName = (a: PlanSummary, b: PlanSummary) => planName(a).localeCompare(planName(b), "vi", { sensitivity: "base" });

export function sortPlans(plans: readonly PlanSummary[], sort: PlanSort): PlanSummary[] {
  const compare =
    sort === "name" ? byName : sort === "progress" ? (a: PlanSummary, b: PlanSummary) => progress(b) - progress(a) || byUpdated(a, b) : byUpdated;
  return [...plans].sort((a, b) => compare(a, b) || a.plan_id.localeCompare(b.plan_id));
}

export function groupValues(plan: PlanSummary, group: Exclude<PlanGroupBy, "none">): string[] {
  if (group === "owner") return [plan.updated_by];
  return [...((group === "problem" ? plan.problems : plan.repos) ?? [])];
}

export type PlanGroup = { key: string | null; plans: PlanSummary[] };

export function groupPlans(plans: readonly PlanSummary[], group: PlanGroupBy): PlanGroup[] {
  if (group === "none") return [{ key: null, plans: [...plans] }];
  const groups = new Map<string, PlanSummary[]>();
  const without: PlanSummary[] = [];
  for (const plan of plans) {
    const values = groupValues(plan, group);
    if (values.length === 0) without.push(plan);
    for (const key of values) groups.set(key, [...(groups.get(key) ?? []), plan]);
  }
  const keys = [...groups.keys()].sort((a, b) => a.localeCompare(b, "en", { numeric: true }));
  const listed: PlanGroup[] = keys.map((key) => ({ key, plans: groups.get(key)! }));
  return without.length > 0 ? [...listed, { key: null, plans: without }] : listed;
}

export function filterChoices(plans: readonly PlanSummary[]): { owners: string[]; problems: string[]; repos: string[] } {
  const sorted = (values: Iterable<string>) => [...new Set(values)].sort((a, b) => a.localeCompare(b, "en", { numeric: true }));
  return {
    owners: sorted(plans.map((plan) => plan.updated_by)),
    problems: sorted(plans.flatMap((plan) => plan.problems ?? [])),
    repos: sorted(plans.flatMap((plan) => plan.repos ?? [])),
  };
}

export function calendarDay(at: Date | string | number, timeZone: string): string {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(
    new Date(at),
  );
  const part = (type: string) => parts.find((item) => item.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")}`;
}

export type ChangeKind = "time" | "yesterday" | "weekday" | "date" | "dateYear";

export function changeKind(day: string, today: string): ChangeKind {
  const before = Math.round((Date.parse(`${today}T00:00:00Z`) - Date.parse(`${day}T00:00:00Z`)) / 86_400_000);
  if (before <= 0) return "time";
  if (before === 1) return "yesterday";
  if (before < 7) return "weekday";
  return day.slice(0, 4) === today.slice(0, 4) ? "date" : "dateYear";
}
