import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import { PROBLEM_REF, type ProblemStatus } from "@/lib/problem-links";
import type { ProblemAggregate, ProjectProblem } from "@/lib/problem-queries";

type Schemas = components["schemas"];
export type ProblemWrite = Schemas["ProjectProblemWrite"];
export type ProblemClose = Schemas["ProjectProblemClose"];

export const CLOSED_STATUSES = ["solved", "dropped"] as const satisfies readonly ProblemStatus[];
export const PROBLEM_AGGREGATES = ["last", "mean", "sum", "count", "p50", "p90"] as const satisfies readonly ProblemAggregate[];

export const PROBLEM_LIMITS = {
  statement: 2000,
  text: 2000,
  reason: 1000,
  note: 1000,
  rank: 10_000,
  windowDays: 90,
  tenant: 100,
} as const;
export const DEFAULT_WINDOW_DAYS = 90;
export const LOGIN_NAME = /^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$/;

export function problemNumber(code: string): number | null {
  return PROBLEM_REF.test(code) ? Number(code.slice(2)) : null;
}

export function nextProblemCode(problems: readonly Pick<ProjectProblem, "number">[]): string {
  return `P-${problems.reduce((highest, problem) => Math.max(highest, problem.number), 0) + 1}`;
}

// Writes: a writer of the project; each fetches the session's CSRF header first, as every write of the web does.

export async function writeProblem(api: ApiClient, project: string, code: string, body: ProblemWrite) {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/projects/{project}/problems/{ref}", { params: { path: { project, ref: code } }, body, headers }));
}

export async function closeProblem(api: ApiClient, project: string, code: string, body: ProblemClose) {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/problems/{ref}/close", { params: { path: { project, ref: code } }, body, headers }));
}

export function reopening(problem: ProjectProblem, note: string): ProblemWrite {
  return {
    statement: problem.statement,
    who: problem.who,
    when: problem.when,
    workaround: problem.workaround,
    metric: problem.metric,
    rank: problem.rank,
    owner: problem.owner,
    status: "open",
    close_reason: null,
    note: note.trim() || null,
    if_revision: problem.revision,
  };
}
