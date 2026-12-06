import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { OpportunityStatus } from "@/lib/opportunity-links";
import type { ProjectOpportunity } from "@/lib/opportunity-queries";

type Schemas = components["schemas"];
export type OpportunityWrite = Schemas["ProjectOpportunityWrite"];
export type OpportunityClose = Schemas["ProjectOpportunityClose"];

export const CLOSED_STATUSES = ["captured", "missed", "dropped"] as const satisfies readonly OpportunityStatus[];

export const OPPORTUNITY_LIMITS = { statement: 2000, text: 2000, reason: 1000, note: 1000, rank: 10_000, answers: 20 } as const;
export const LOGIN_NAME = /^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$/;
export const ANSWER_REF = /^(?:[a-z0-9][a-z0-9-]{0,99}\/)?P-[1-9][0-9]{0,8}$/;

export function nextOpportunityCode(opportunities: readonly Pick<ProjectOpportunity, "number">[]): string {
  return `O-${opportunities.reduce((highest, one) => Math.max(highest, one.number), 0) + 1}`;
}

export async function writeOpportunity(api: ApiClient, project: string, code: string, body: OpportunityWrite) {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/projects/{project}/opportunities/{ref}", { params: { path: { project, ref: code } }, body, headers }));
}

export async function closeOpportunity(api: ApiClient, project: string, code: string, body: OpportunityClose) {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/opportunities/{ref}/close", { params: { path: { project, ref: code } }, body, headers }));
}

export function reopening(held: ProjectOpportunity, note: string): OpportunityWrite {
  return {
    statement: held.statement,
    beneficiary: held.beneficiary,
    leverage: held.leverage,
    window_until: held.window_until,
    window_note: held.window_note,
    answers: held.answers,
    metric: held.metric,
    rank: held.rank,
    owner: held.owner,
    status: "open",
    close_reason: null,
    note: note.trim() || null,
    if_revision: held.revision,
  };
}
