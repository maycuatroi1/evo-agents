import { queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

import { srsKeys } from "./api";

/**
 * The acceptance criteria of a use case and their results (evo_agents.hub.server.srs.routes, under
 * /v1/x/srs/{project}/documents/{slug}/use-cases/{ref}/acceptance): read by any member, recorded, cleared or waived by
 * a writer with the session's CSRF header. Their keys sit under the document's, so a refresh of the document reads them.
 */
type Schemas = components["schemas"];
export type SrsUseCaseAcceptance = Schemas["SrsUseCaseAcceptance"];
export type SrsCriterion = Schemas["SrsCriterion"];
export type SrsAcceptanceResult = Schemas["SrsAcceptanceResult"];
export type SrsEvidence = Schemas["SrsEvidence"];
export type SrsEvidenceIn = Schemas["SrsEvidenceIn"];
export type SrsAcceptanceIn = Schemas["SrsAcceptanceIn"];
export type CriterionState = SrsCriterion["state"];
export type EvidenceKind = SrsEvidence["kind"];

export const acceptanceKey = (project: string, slug: string, ref: string, version: number) =>
  [...srsKeys.document(project, slug), "acceptance", ref, version] as const;

export const srsAcceptanceQuery = (api: ApiSource, project: string, slug: string, ref: string, version: number) =>
  queryOptions({
    queryKey: acceptanceKey(project, slug, ref, version),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/x/srs/{project}/documents/{slug}/use-cases/{ref}/acceptance", {
          params: { path: { project, slug, ref }, query: { version } },
          signal,
        }),
      ),
  });

type Target = { project: string; slug: string; ref: string; criterion: string };

export async function recordAcceptance(api: ApiClient, target: Target, body: SrsAcceptanceIn) {
  const headers = await csrfHeaders(api);
  const { project, slug, ref, criterion } = target;
  return call(
    api.POST("/v1/x/srs/{project}/documents/{slug}/use-cases/{ref}/acceptance/{criterion}", {
      params: { path: { project, slug, ref, criterion } },
      body,
      headers,
    }),
  );
}

export async function clearAcceptance(api: ApiClient, target: Target, version: number, note: string) {
  const headers = await csrfHeaders(api);
  const { project, slug, ref, criterion } = target;
  return call(
    api.POST("/v1/x/srs/{project}/documents/{slug}/use-cases/{ref}/acceptance/{criterion}/clear", {
      params: { path: { project, slug, ref, criterion } },
      body: { version, note },
      headers,
    }),
  );
}

export async function waiveAcceptance(api: ApiClient, target: Target, version: number, reason: string) {
  const headers = await csrfHeaders(api);
  const { project, slug, ref, criterion } = target;
  return call(
    api.POST("/v1/x/srs/{project}/documents/{slug}/use-cases/{ref}/acceptance/{criterion}/waive", {
      params: { path: { project, slug, ref, criterion } },
      body: { version, reason },
      headers,
    }),
  );
}

/** The outputs one run holds, to open one an evidence names (the viewer reads their URLs). */
export const runOutputsQuery = (api: ApiSource, project: string, runId: number) =>
  queryOptions({
    queryKey: [...srsKeys.all(project), "run-outputs", runId] as const,
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/runs/{run_id}/outputs", { params: { path: { project, run_id: runId } }, signal })),
  });
