import { queryOptions } from "@tanstack/react-query";

import { call } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

export { PROBLEM_REF, PROBLEM_STATUSES, type ProblemStatus, problemsHref, problemsOf } from "@/lib/problem-links";

type Schemas = components["schemas"];
export type ProjectProblem = Schemas["ProjectProblem"];
export type ProjectProblemShown = Schemas["ProjectProblemShown"];
export type ProblemRevision = Schemas["ProblemRevision"];
export type ProblemMetric = Schemas["ProblemMetric"];
export type ProblemGoal = Schemas["ProblemGoal"];
export type ProblemClaim = Schemas["ProblemClaim"];
export type ProblemPlan = Schemas["ProblemPlan"];
export type ProblemAggregate = ProblemMetric["aggregate"];

export const problemKeys = {
  all: (project: string) => ["projects", project, "problems"] as const,
  list: (project: string) => ["projects", project, "problems", "list"] as const,
  one: (project: string, code: string) => ["projects", project, "problems", "one", code] as const,
  revisions: (project: string, code: string) => ["projects", project, "problems", "revisions", code] as const,
};

export const problemsQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: problemKeys.list(project),
    queryFn: ({ signal }) => call(api().GET("/v1/projects/{project}/problems", { params: { path: { project } }, signal })),
  });

export const problemQuery = (api: ApiSource, project: string, code: string) =>
  queryOptions({
    queryKey: problemKeys.one(project, code),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/problems/{ref}", { params: { path: { project, ref: code } }, signal })),
  });

export const problemRevisionsQuery = (api: ApiSource, project: string, code: string) =>
  queryOptions({
    queryKey: problemKeys.revisions(project, code),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/problems/{ref}/revisions", { params: { path: { project, ref: code } }, signal })),
  });
