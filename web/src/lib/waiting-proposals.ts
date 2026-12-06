import { queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

type Schemas = components["schemas"];
export type BuilderProposal = Schemas["BuilderProposal"];
export type ProposalAnswer = Schemas["BuilderProposalAnswer"]["answer"];
export type WaitingKind = "problem" | "opportunity";

export type ProposedLine = {
  source_kind: string;
  source_uri: string;
  excerpt: string;
  signal: string;
  speaker?: string | null;
  locator?: string | null;
};

export const waitingKeys = {
  all: (project: string) => ["projects", project, "builder", "waiting"] as const,
  of: (project: string, kind: WaitingKind) => ["projects", project, "builder", "waiting", kind] as const,
};

export const waitingProposalsQuery = (api: ApiSource, project: string, kind: WaitingKind) =>
  queryOptions({
    queryKey: waitingKeys.of(project, kind),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/x/builder/{project}/proposals/waiting", { params: { path: { project }, query: { kind } }, signal })),
  });

export async function answerProposal(api: ApiClient, project: string, id: number, answer: ProposalAnswer) {
  const headers = await csrfHeaders(api);
  return call(
    api.POST("/v1/x/builder/{project}/proposals/{proposal_id}/answer", {
      params: { path: { project, proposal_id: id } },
      body: { answer },
      headers,
    }),
  );
}

export type ProposalMakes = {
  what: "new" | "evidence" | "change";
  code: string | null;
  statement: string | null;
  sets: Record<string, unknown>;
  lines: ProposedLine[];
};

export function proposalMakes(proposal: BuilderProposal, kind: WaitingKind): ProposalMakes {
  const change = proposal.change as { set?: Record<string, unknown>; unset?: string[]; evidence?: ProposedLine[] };
  const sets = change.set ?? {};
  const lines = Array.isArray(change.evidence) ? change.evidence : [];
  const statement = typeof sets.statement === "string" ? sets.statement : null;
  const base = { code: proposal.target[kind] ?? null, statement, sets, lines };
  if (proposal.base_version === 0) return { what: "new", ...base };
  if (lines.length > 0 && Object.keys(sets).length === 0 && (change.unset ?? []).length === 0) return { what: "evidence", ...base };
  return { what: "change", ...base };
}
