import { keepPreviousData, queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

type Schemas = components["schemas"];
export type Memory = Schemas["Memory"];
export type FoundMemory = Schemas["Found"];
export type RevisionSummary = Schemas["RevisionSummary"];
export type MemoryRevision = Schemas["MemoryRevision"];
export type Revisions = Schemas["Revisions"];
export type Provenance = Schemas["Provenance"];

export type MemoryScope = { kind: "project"; project: string } | { kind: "personal" };

export type MemoryList = { items: Memory[]; truncated: boolean };

export const LIST_PAGE = 500;
export const LIST_PAGES = 10;
export const SEARCH_LIMIT = 50;
export const REVISIONS_PAGE = 50;

function scopeKey(scope: MemoryScope): string {
  return scope.kind === "project" ? `project:${scope.project}` : "personal";
}

function scopeQuery(scope: MemoryScope) {
  return scope.kind === "project"
    ? { scope: "project" as const, project: scope.project }
    : { scope: "personal" as const };
}

const agentQuery = (agent: string | null) => (agent ? { agent } : {});
const agentKey = (agent: string | null) => (agent ? [`agent:${agent}`] : []);

export const memoryKeys = {
  all: ["memories"] as const,
  list: (scope: MemoryScope, agent: string | null = null) => ["memories", "list", scopeKey(scope), ...agentKey(agent)] as const,
  search: (scope: MemoryScope, q: string, location: string | null, agent: string | null = null) =>
    ["memories", "search", scopeKey(scope), q, location ?? "", ...agentKey(agent)] as const,
  one: (id: number) => ["memories", "one", id] as const,
  revisions: (id: number) => ["memories", "revisions", id] as const,
  revision: (id: number, revision: number) => ["memories", "revision", id, revision] as const,
  latest: (id: number, revision: number) => ["memories", "latest", id, revision] as const,
};

export const memoryListQuery = (api: ApiSource, scope: MemoryScope, agent: string | null = null) =>
  queryOptions({
    queryKey: memoryKeys.list(scope, agent),
    queryFn: async ({ signal }): Promise<MemoryList> => {
      const items: Memory[] = [];
      let cursor: string | undefined;
      for (let page = 0; page < LIST_PAGES; page += 1) {
        const query = { ...scopeQuery(scope), ...agentQuery(agent), limit: LIST_PAGE, ...(cursor ? { cursor } : {}) };
        const data = await call(api().GET("/v1/memories", { params: { query }, signal }));
        items.push(...data.items);
        if (!data.next_cursor) return { items, truncated: false };
        cursor = data.next_cursor;
      }
      return { items, truncated: true };
    },
  });

export const memorySearchQuery = (
  api: ApiSource,
  scope: MemoryScope,
  q: string,
  location: string | null,
  agent: string | null = null,
) =>
  queryOptions({
    queryKey: memoryKeys.search(scope, q, location, agent),
    queryFn: async ({ signal }) => {
      const query = { ...scopeQuery(scope), ...agentQuery(agent), q, limit: SEARCH_LIMIT, ...(location ? { location } : {}) };
      return (await call(api().GET("/v1/memories/search", { params: { query }, signal }))).items;
    },
    placeholderData: keepPreviousData, // the last results stay while the next query runs, instead of a skeleton
  });

export const memoryQuery = (api: ApiSource, id: number) =>
  queryOptions({
    queryKey: memoryKeys.one(id),
    queryFn: ({ signal }) => call(api().GET("/v1/memories/{memory_id}", { params: { path: { memory_id: id } }, signal })),
  });

export const memoryRevisionsQuery = (api: ApiSource, id: number) =>
  queryOptions({
    queryKey: memoryKeys.revisions(id),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/memories/{memory_id}/revisions", {
          params: { path: { memory_id: id }, query: { limit: REVISIONS_PAGE } },
          signal,
        }),
      ),
  });

export const latestRevisionQuery = (api: ApiSource, id: number, revision: number) =>
  queryOptions({
    queryKey: memoryKeys.latest(id, revision),
    queryFn: async ({ signal }) => {
      const page = await call(
        api().GET("/v1/memories/{memory_id}/revisions", { params: { path: { memory_id: id }, query: { limit: 1 } }, signal }),
      );
      return page.items[0] ?? null;
    },
    staleTime: Infinity, // keyed by the revision, which never changes
  });

export async function restoreMemory(api: ApiClient, id: number): Promise<Memory> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/memories/{memory_id}/restore", { params: { path: { memory_id: id } }, headers }));
}

export function olderRevisions(api: ApiSource, id: number, before: number, signal?: AbortSignal) {
  return call(
    api().GET("/v1/memories/{memory_id}/revisions", {
      params: { path: { memory_id: id }, query: { limit: REVISIONS_PAGE, before } },
      signal,
    }),
  );
}

export const memoryRevisionQuery = (api: ApiSource, id: number, revision: number) =>
  queryOptions({
    queryKey: memoryKeys.revision(id, revision),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/memories/{memory_id}/revisions/{revision}", {
          params: { path: { memory_id: id, revision } },
          signal,
        }),
      ),
    staleTime: Infinity, // a revision never changes
  });

export function parseMemoryId(text: string): number | null {
  if (!/^[1-9][0-9]{0,15}$/.test(text)) return null;
  const id = Number(text);
  return Number.isSafeInteger(id) ? id : null;
}

export function parseRevision(text: string | string[] | undefined): number | null {
  if (typeof text !== "string" || !/^[1-9][0-9]{0,9}$/.test(text)) return null;
  const revision = Number(text);
  return revision <= 2 ** 31 - 1 ? revision : null;
}
