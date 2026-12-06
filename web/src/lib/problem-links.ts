import type { Route } from "next";

import type { components } from "@/lib/api/schema";

export type ProblemStatus = components["schemas"]["ProjectProblem"]["status"];

export const PROBLEM_STATUSES = ["open", "solved", "dropped"] as const satisfies readonly ProblemStatus[];
export const PROBLEM_REF = /^P-[1-9][0-9]{0,8}$/;

export function problemsHref(project: string, code?: string): Route {
  const base = `/p/${encodeURIComponent(project)}/problems`;
  return (code ? `${base}/${encodeURIComponent(code)}` : base) as Route;
}

export function problemsOf(body: unknown): string[] {
  if (typeof body !== "object" || body === null) return [];
  const listed = (body as { problems?: unknown }).problems;
  if (!Array.isArray(listed)) return [];
  return [...new Set(listed.filter((code): code is string => typeof code === "string" && PROBLEM_REF.test(code)))];
}
