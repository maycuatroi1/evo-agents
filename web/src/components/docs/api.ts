import { keepPreviousData, queryOptions } from "@tanstack/react-query";

import { browserApi } from "@/lib/api/browser";
import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import { fromResponse, networkError } from "@/lib/api/errors";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

type Schemas = components["schemas"];
export type DocsDocumentSummary = Schemas["DocsDocumentSummary"];
export type DocsFolder = Schemas["DocsFolder"];
export type DocsFolderPage = Schemas["DocsFolderPage"];
export type DocsDocument = Schemas["DocsDocument"];
export type DocsVersion = Schemas["DocsVersion"];
export type DocsVersionDetail = Schemas["DocsVersionDetail"];
export type DocsImage = Schemas["DocsImage"];
export type DocsSave = Schemas["DocsSave"];
export type DocsSaved = Schemas["DocsSaved"];
export type DocsUploadedImage = Schemas["DocsUploadedImage"];

export const PLUGIN = "docs";

export const docsKeys = {
  all: (project: string) => ["projects", project, "plugins", "x", PLUGIN] as const,
  documents: (project: string) => [...docsKeys.all(project), "documents"] as const,
  folders: (project: string) => [...docsKeys.all(project), "folders"] as const,
  folder: (project: string, view: DocsView) => [...docsKeys.folders(project), view] as const,
  document: (project: string, slug: string) => [...docsKeys.documents(project), slug] as const,
  version: (project: string, slug: string, version: number | null) =>
    [...docsKeys.document(project, slug), "version", version ?? "latest"] as const,
};

export const docsDocumentsQuery = (api: ApiSource, project: string, archived = false) =>
  queryOptions({
    queryKey: archived ? [...docsKeys.all(project), "documents-archived"] : docsKeys.documents(project),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/x/docs/{project}/documents", {
          params: { path: { project }, query: archived ? { all: true } : {} },
          signal,
        }),
      ),
  });

export type DocsView = { folder: string; q: string; archived: boolean; cursor: string };

export const docsFolderQuery = (api: ApiSource, project: string, view: DocsView) =>
  queryOptions({
    queryKey: docsKeys.folder(project, view),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/x/docs/{project}/folders", {
          params: {
            path: { project },
            query: {
              ...(view.folder ? { folder: view.folder } : {}),
              ...(view.q ? { q: view.q } : {}),
              ...(view.archived ? { all: true } : {}),
              ...(view.cursor ? { cursor: view.cursor } : {}),
            },
          },
          signal,
        }),
      ),
    placeholderData: keepPreviousData,
  });

export const docsDocumentQuery = (api: ApiSource, project: string, slug: string, version: number | null) =>
  queryOptions({
    queryKey: docsKeys.version(project, slug, version),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/x/docs/{project}/documents/{slug}", {
          params: { path: { project, slug }, query: version === null ? {} : { version } },
          signal,
        }),
      ),
  });

export async function saveDocument(api: ApiClient, project: string, slug: string, body: DocsSave): Promise<DocsSaved> {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/x/docs/{project}/documents/{slug}", { params: { path: { project, slug } }, body, headers }));
}

export async function archiveDocument(api: ApiClient, project: string, slug: string, archived: boolean) {
  const headers = await csrfHeaders(api);
  const params = { path: { project, slug } };
  return archived
    ? call(api.POST("/v1/x/docs/{project}/documents/{slug}/archive", { params, headers }))
    : call(api.POST("/v1/x/docs/{project}/documents/{slug}/unarchive", { params, headers }));
}

export async function sandboxDocument(api: ApiClient, project: string, slug: string, sandboxed: boolean) {
  const headers = await csrfHeaders(api);
  return call(
    api.PUT("/v1/x/docs/{project}/documents/{slug}/sandbox", { params: { path: { project, slug } }, body: { sandboxed }, headers }),
  );
}

export async function uploadImage(project: string, file: File): Promise<DocsUploadedImage> {
  const headers = await csrfHeaders(browserApi());
  let response: Response;
  try {
    response = await fetch(`/v1/x/docs/${encodeURIComponent(project)}/images`, {
      method: "POST",
      body: file,
      headers: { ...headers, accept: "application/json", "content-type": file.type || "application/octet-stream" },
      credentials: "same-origin",
    });
  } catch (cause) {
    throw networkError(cause);
  }
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) throw fromResponse(response, body);
  return body as DocsUploadedImage;
}
