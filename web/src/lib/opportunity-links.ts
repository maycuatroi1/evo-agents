import type { Route } from "next";

import type { components } from "@/lib/api/schema";

export type OpportunityStatus = components["schemas"]["ProjectOpportunity"]["status"];

export const OPPORTUNITY_STATUSES = ["open", "captured", "missed", "dropped"] as const satisfies readonly OpportunityStatus[];
export const OPPORTUNITY_REF = /^O-[1-9][0-9]{0,8}$/;

export function opportunitiesHref(project: string, code?: string): Route {
  const base = `/p/${encodeURIComponent(project)}/opportunities`;
  return (code ? `${base}/${encodeURIComponent(code)}` : base) as Route;
}
