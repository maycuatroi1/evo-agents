import { queryOptions } from "@tanstack/react-query";

import { call } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

/**
 * The read of the rules a member sees in a project (plan corrections-reach-every-run; `evo_agents/hub/server/rules`):
 * the project's rules and their own personal ones, by code R-<number>, active first. A reader of the project reads
 * them; nobody reads another's personal rule.
 */
export type Rule = components["schemas"]["Rule"];
export type RuleStatus = Rule["status"];

export const RULE_STATUSES: readonly RuleStatus[] = ["active", "proposed", "retired"];

export const ruleKeys = {
  list: (project: string) => ["projects", project, "rules", "list"] as const,
};

/** The project's rules and the visitor's personal ones, at their newest revision. */
export const rulesQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: ruleKeys.list(project),
    queryFn: ({ signal }) => call(api().GET("/v1/rules", { params: { query: { project } }, signal })),
  });

/** How a rule's scope reads: personal, project, or repo:NAME[:PATH]. */
export function scopeText(rule: Pick<Rule, "scope" | "repo" | "path">): string {
  if (rule.scope !== "repo") return rule.scope;
  return rule.path ? `repo:${rule.repo}:${rule.path}` : `repo:${rule.repo}`;
}
