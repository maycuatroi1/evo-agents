import type { components } from "@/lib/api/schema";

type Schemas = components["schemas"];
export type PlanSummary = Schemas["PlanSummary"];
export type Plan = Schemas["Plan"];
export type PlanRevision = Schemas["Revision"];
export type PlanDiff = Schemas["PlanDiff"];
export type PlanDiffHunk = Schemas["PlanDiffHunk"];
export type PlanDiffLine = Schemas["PlanDiffLine"];
export type PlanArea = PlanSummary["area"];

export const PLAN_ID = /^[a-z0-9][a-z0-9-]{0,99}$/;

export const STEP_STATUSES = ["pending", "in_progress", "blocked", "done"] as const;
export type StepStatus = (typeof STEP_STATUSES)[number];
export type StepGroup = StepStatus | "other";
export const STEP_GROUPS: readonly StepGroup[] = [...STEP_STATUSES, "other"];

export const REPO_STATUSES = ["merged", "done", "in_progress", "pending", "not-needed"] as const;
export type RepoStatus = (typeof REPO_STATUSES)[number];

export type PlanStep = {
  key: string;
  index: number;
  title: string | null;
  repo: string | null;
  what: string | null;
  verify: string | null;
  note: string | null;
  evidence: string | null;
  doneAt: string | null;
  group: StepGroup;
  rawStatus: string | null;
  blocking: boolean | null;
  dependsOn: string[];
  extra: [string, unknown][];
};

export type PlanRepo = {
  repo: string;
  branch: string | null;
  order: string | null;
  status: string | null;
  dependsOn: string[];
  scope: string | null;
  mergedInto: string | null;
  mergedAt: string | null;
  doneAt: string | null;
  pr: string | null;
  note: string | null;
};

export type PlanView = {
  id: string;
  title: string | null;
  goal: string | null;
  context: string | null;
  status: string | null;
  createdAt: string | null;
  steps: PlanStep[];
  repos: PlanRepo[];
  sections: [string, unknown][];
};

const SHOWN = new Set(["id", "title", "goal", "context", "status", "created_at", "steps", "repos", "hub"]);
const STEP_SHOWN = new Set([
  "id",
  "order",
  "title",
  "repo",
  "what",
  "verify",
  "note",
  "evidence",
  "done_at",
  "status",
  "blocking",
  "depends_on",
]);

export type JsonObject = { [key: string]: unknown };

export function isObject(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function text(value: unknown): string | null {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return null;
}

function keys(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.map(text).filter((key): key is string => key !== null);
}

function isStepStatus(value: string | null): value is StepStatus {
  return value !== null && (STEP_STATUSES as readonly string[]).includes(value);
}

export function stepKey(step: unknown, index: number): string {
  if (isObject(step)) {
    for (const name of ["id", "order"]) {
      const found = text(step[name]);
      if (found !== null) return found;
    }
  }
  return String(index);
}

export function parseStep(step: unknown, index: number): PlanStep {
  const data = isObject(step) ? step : { what: text(step) };
  const status = text(data.status);
  return {
    key: stepKey(step, index),
    index,
    title: text(data.title),
    repo: text(data.repo),
    what: text(data.what),
    verify: text(data.verify),
    note: text(data.note),
    evidence: text(data.evidence),
    doneAt: text(data.done_at),
    group: status === null ? "pending" : isStepStatus(status) ? status : "other",
    rawStatus: isStepStatus(status) ? null : status,
    blocking: typeof data.blocking === "boolean" ? data.blocking : null,
    dependsOn: keys(data.depends_on),
    extra: Object.entries(data)
      .filter(([key]) => !STEP_SHOWN.has(key))
      .sort(([a], [b]) => a.localeCompare(b)),
  };
}

function parseRepo(item: unknown): PlanRepo | null {
  if (!isObject(item)) {
    const name = text(item);
    return name === null
      ? null
      : {
          repo: name,
          branch: null,
          order: null,
          status: null,
          dependsOn: [],
          scope: null,
          mergedInto: null,
          mergedAt: null,
          doneAt: null,
          pr: null,
          note: null,
        };
  }
  const repo = text(item.repo);
  if (repo === null) return null;
  return {
    repo,
    branch: text(item.branch),
    order: text(item.order),
    status: text(item.status),
    dependsOn: keys(item.depends_on),
    scope: text(item.scope),
    mergedInto: text(item.merged_into),
    mergedAt: text(item.merged_at),
    doneAt: text(item.done_at),
    pr: text(item.pr),
    note: text(item.note),
  };
}

export function parsePlan(body: JsonObject, fallbackId = ""): PlanView {
  const steps = Array.isArray(body.steps) ? body.steps : [];
  const repos = Array.isArray(body.repos) ? body.repos : [];
  return {
    id: text(body.id) ?? fallbackId,
    title: text(body.title),
    goal: text(body.goal),
    context: text(body.context),
    status: text(body.status),
    createdAt: text(body.created_at),
    steps: steps.map(parseStep),
    repos: repos.map(parseRepo).filter((repo): repo is PlanRepo => repo !== null),
    sections: Object.entries(body).filter(([key, value]) => !SHOWN.has(key) && value !== null && value !== undefined),
  };
}

export type StepCounts = Record<StepGroup, number> & { total: number };

export function countSteps(steps: readonly Pick<PlanStep, "group">[]): StepCounts {
  const counts: StepCounts = { pending: 0, in_progress: 0, blocked: 0, done: 0, other: 0, total: steps.length };
  for (const step of steps) counts[step.group] += 1;
  return counts;
}

export function planState(
  area: PlanArea,
  counts: StepCounts | null,
  planRunActive = false,
): "pending" | "active" | "blocked" | "completed" {
  if (area === "completed") return "completed";
  if (planRunActive) return "active";
  if (counts && counts.blocked > 0 && counts.blocked === counts.total - counts.done) return "blocked";
  return "pending";
}

export function percent(done: number, total: number): number {
  if (total <= 0) return 0;
  return Math.floor((done / total) * 100);
}

export function dependents(steps: readonly PlanStep[], key: string): PlanStep[] {
  return steps.filter((step) => step.dependsOn.includes(key));
}

export function stepLabel(step: Pick<PlanStep, "key" | "title" | "what">): string {
  const name = step.title ?? step.what?.split("\n")[0] ?? "";
  return name.length > 120 ? `${name.slice(0, 119)}…` : name;
}

export function filterSteps(steps: readonly PlanStep[], query: string, repo: string): PlanStep[] {
  const needle = query.trim().toLocaleLowerCase("vi");
  return steps.filter((step) => {
    if (repo && step.repo !== repo) return false;
    if (!needle) return true;
    return [step.key, step.title, step.repo, step.what].some(
      (value) => value !== null && value.toLocaleLowerCase("vi").includes(needle),
    );
  });
}

export function stepRepos(steps: readonly PlanStep[]): string[] {
  return [...new Set(steps.map((step) => step.repo).filter((repo): repo is string => repo !== null))].sort();
}

// Revisions and their diff

export function comparedPair(
  revisions: readonly Pick<PlanRevision, "revision">[],
  from: number | null,
  to: number | null,
): { from: number; to: number } | null {
  const numbers = revisions.map((r) => r.revision).sort((a, b) => a - b);
  if (numbers.length === 0) return null;
  if (from !== null && to !== null && numbers.includes(from) && numbers.includes(to)) return { from, to };
  if (numbers.length === 1) return { from: numbers[0], to: numbers[0] };
  return { from: numbers[numbers.length - 2], to: numbers[numbers.length - 1] };
}

export function previousRevision(revisions: readonly Pick<PlanRevision, "revision">[], revision: number): number | null {
  const earlier = revisions.map((r) => r.revision).filter((r) => r < revision);
  return earlier.length ? Math.max(...earlier) : null;
}

export function revisionParam(value: string | string[] | undefined): number | null {
  const raw = Array.isArray(value) ? value[0] : value;
  if (!raw || !/^[1-9]\d{0,8}$/.test(raw)) return null;
  return Number(raw);
}

export type SplitRow =
  | { kind: "context"; left: PlanDiffLine; right: PlanDiffLine }
  | { kind: "change"; left: PlanDiffLine | null; right: PlanDiffLine | null };

export function splitRows(hunk: Pick<PlanDiffHunk, "lines">): SplitRow[] {
  const rows: SplitRow[] = [];
  let removed: PlanDiffLine[] = [];
  let added: PlanDiffLine[] = [];
  const flush = () => {
    for (let i = 0; i < Math.max(removed.length, added.length); i += 1) {
      rows.push({ kind: "change", left: removed[i] ?? null, right: added[i] ?? null });
    }
    removed = [];
    added = [];
  };
  for (const line of hunk.lines) {
    if (line.kind === "context") {
      flush();
      rows.push({ kind: "context", left: line, right: line });
    } else if (line.kind === "removed") {
      if (added.length) flush();
      removed.push(line);
    } else {
      added.push(line);
    }
  }
  flush();
  return rows;
}
