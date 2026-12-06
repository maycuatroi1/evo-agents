import { queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import { pluginKeys } from "@/lib/plugin-queries";
import type { ApiSource } from "@/lib/queries";

type Schemas = components["schemas"];
export type SrsDocumentSummary = Schemas["SrsDocumentSummary"];
export type SrsDocument = Schemas["SrsDocument"];
export type SrsVersion = Schemas["SrsVersion"];
export type SrsVersionDetail = Schemas["SrsVersionDetail"];
export type SrsReview = Schemas["SrsReview"];
export type SrsUseCase = Schemas["SrsUseCase"];
export type SrsUseCaseReview = Schemas["SrsUseCaseReview"];
export type SrsVersionCases = Schemas["SrsVersionCases"];
export type SrsQueuedVersion = Schemas["SrsQueuedVersion"];
export type SrsQueuedUseCase = Schemas["SrsQueuedUseCase"];
export type UseCaseState = SrsUseCase["state"];
export type SrsItem = Schemas["SrsItem"];
export type SrsProblem = Schemas["SrsProblem"];
export type SrsDiff = Schemas["SrsDiff"];
export type SrsDiffItem = Schemas["SrsDiffItem"];
export type SrsComment = Schemas["SrsComment"];
export type SrsImportResult = Schemas["SrsImportResult"];
export type SrsPreview = Schemas["SrsPreview"];
export type SrsSave = Schemas["SrsSave"];
export type SrsChange = Schemas["SrsChange"];
export type SrsReviewIn = Schemas["SrsReviewIn"];
export type SrsCommentIn = Schemas["SrsCommentIn"];
export type SrsImport = Schemas["SrsImport"];
export type SrsFinding = Schemas["SrsFinding"];
export type SrsFindingSource = Schemas["SrsFindingSource"];
export type SrsReviewRun = Schemas["SrsReviewRun"];
export type SrsSettleIn = Schemas["SrsSettleIn"];
export type VersionState = SrsVersion["state"];
export type ItemKind = SrsItem["kind"];
export type DocumentKind = SrsDocumentSummary["kind"];
export type ReviewRole = NonNullable<SrsReview["role"]>;

export const PLUGIN = "srs";

export const srsKeys = {
  all: (project: string) => ["projects", project, "plugins", "x", PLUGIN] as const,
  documents: (project: string) => [...srsKeys.all(project), "documents"] as const,
  document: (project: string, slug: string) => [...srsKeys.documents(project), slug] as const,
  version: (project: string, slug: string, version: number | null) =>
    [...srsKeys.document(project, slug), "version", version ?? "latest"] as const,
  diff: (project: string, slug: string, from: number, to: number) =>
    [...srsKeys.document(project, slug), "diff", from, to] as const,
  comments: (project: string, slug: string) => [...srsKeys.document(project, slug), "comments"] as const,
  findings: (project: string, slug: string) => [...srsKeys.document(project, slug), "findings"] as const,
  openFindings: (project: string, slug: string) => [...srsKeys.findings(project, slug), "open"] as const,
  reviews: (project: string) => [...srsKeys.all(project), "reviews"] as const,
};

export const srsDocumentsQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: srsKeys.documents(project),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/x/srs/{project}/documents", { params: { path: { project } }, signal })),
  });

export const srsReviewQueueQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: srsKeys.reviews(project),
    queryFn: ({ signal }) => call(api().GET("/v1/x/srs/{project}/reviews", { params: { path: { project } }, signal })),
  });

export const srsDocumentQuery = (api: ApiSource, project: string, slug: string, version: number | null) =>
  queryOptions({
    queryKey: srsKeys.version(project, slug, version),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/x/srs/{project}/documents/{slug}", {
          params: { path: { project, slug }, query: version === null ? {} : { version } },
          signal,
        }),
      ),
  });

export const srsDiffQuery = (api: ApiSource, project: string, slug: string, from: number, to: number) =>
  queryOptions({
    queryKey: srsKeys.diff(project, slug, from, to),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/x/srs/{project}/documents/{slug}/diff", {
          params: { path: { project, slug }, query: { from, to } },
          signal,
        }),
      ),
  });

export const srsCommentsQuery = (api: ApiSource, project: string, slug: string) =>
  queryOptions({
    queryKey: srsKeys.comments(project, slug),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/x/srs/{project}/documents/{slug}/comments", { params: { path: { project, slug } }, signal })),
  });

export const srsFindingsQuery = (api: ApiSource, project: string, slug: string) =>
  queryOptions({
    queryKey: srsKeys.findings(project, slug),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/x/srs/{project}/documents/{slug}/findings", { params: { path: { project, slug } }, signal })),
  });

export const srsOpenFindingsQuery = (api: ApiSource, project: string, slug: string) =>
  queryOptions({
    queryKey: srsKeys.openFindings(project, slug),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/x/srs/{project}/documents/{slug}/findings", {
          params: { path: { project, slug }, query: { status: "open" } },
          signal,
        }),
      ),
  });

export const srsConfigQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: pluginKeys.effective(project, PLUGIN),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/projects/{project}/plugins/{name}/config/effective", {
          params: { path: { project, name: PLUGIN } },
          signal,
        }),
      ),
  });

// Writes, each with the session's CSRF header

export async function exportMarkdown(api: ApiClient, project: string, slug: string, version: number) {
  return call(
    api.GET("/v1/x/srs/{project}/documents/{slug}/export", { params: { path: { project, slug }, query: { version } } }),
  );
}

export async function saveVersion(api: ApiClient, project: string, slug: string, body: SrsSave) {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/x/srs/{project}/documents/{slug}/versions", { params: { path: { project, slug } }, body, headers }));
}

export async function submitVersion(api: ApiClient, project: string, slug: string, number: number) {
  const headers = await csrfHeaders(api);
  const params = { path: { project, slug, number } };
  return call(api.POST("/v1/x/srs/{project}/documents/{slug}/versions/{number}/submit", { params, headers }));
}

export async function reviewVersion(api: ApiClient, project: string, slug: string, number: number, body: SrsReviewIn) {
  const headers = await csrfHeaders(api);
  const params = { path: { project, slug, number } };
  return call(api.POST("/v1/x/srs/{project}/documents/{slug}/versions/{number}/reviews", { params, body, headers }));
}

export async function reviewUseCase(api: ApiClient, project: string, slug: string, number: number, ref: string, body: SrsReviewIn) {
  const headers = await csrfHeaders(api);
  const params = { path: { project, slug, number, ref } };
  return call(api.POST("/v1/x/srs/{project}/documents/{slug}/versions/{number}/items/{ref}/reviews", { params, body, headers }));
}

export async function settleFinding(api: ApiClient, project: string, slug: string, findingId: number, body: SrsSettleIn) {
  const headers = await csrfHeaders(api);
  const params = { path: { project, slug, finding_id: findingId } };
  return call(api.POST("/v1/x/srs/{project}/documents/{slug}/findings/{finding_id}/settle", { params, body, headers }));
}

export async function addComment(api: ApiClient, project: string, slug: string, body: SrsCommentIn) {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/x/srs/{project}/documents/{slug}/comments", { params: { path: { project, slug } }, body, headers }));
}

export async function resolveComment(api: ApiClient, project: string, slug: string, commentId: number) {
  const headers = await csrfHeaders(api);
  const params = { path: { project, slug, comment_id: commentId } };
  return call(api.POST("/v1/x/srs/{project}/documents/{slug}/comments/{comment_id}/resolve", { params, headers }));
}

export async function reopenComment(api: ApiClient, project: string, slug: string, commentId: number) {
  const headers = await csrfHeaders(api);
  const params = { path: { project, slug, comment_id: commentId } };
  return call(api.POST("/v1/x/srs/{project}/documents/{slug}/comments/{comment_id}/reopen", { params, headers }));
}

export async function submitUseCase(api: ApiClient, project: string, slug: string, ref: string) {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/x/srs/{project}/documents/{slug}/use-cases/{ref}/submit", { params: { path: { project, slug, ref } }, headers }));
}

export async function importMarkdown(api: ApiClient, project: string, body: SrsImport) {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/x/srs/{project}/import", { params: { path: { project } }, body, headers }));
}
