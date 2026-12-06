import { queryOptions } from "@tanstack/react-query";

import { call } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

export type Rule = components["schemas"]["Rule"];
export type RuleStatus = Rule["status"];

export const RULE_STATUSES: readonly RuleStatus[] = ["active", "proposed", "retired"];

export const ruleKeys = {
  list: (project: string) => ["projects", project, "rules", "list"] as const,
};

export const rulesQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: ruleKeys.list(project),
    queryFn: ({ signal }) => call(api().GET("/v1/rules", { params: { query: { project } }, signal })),
  });

export function scopeText(rule: Pick<Rule, "scope" | "repo" | "path">): string {
  if (rule.scope !== "repo") return rule.scope;
  return rule.path ? `repo:${rule.repo}:${rule.path}` : `repo:${rule.repo}`;
}
