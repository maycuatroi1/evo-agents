import { queryOptions } from "@tanstack/react-query";

import { call } from "@/lib/api/client";
import type { ApiSource } from "@/lib/queries";

export const entityKeys = {
  graph: (project: string, limit: number, code = false) => ["kg", project, "entity-graph", limit, code] as const,
  around: (project: string, id: string, depth: number, limit: number, code = false) =>
    ["kg", project, "entity-around", id, depth, limit, code] as const,
  entity: (project: string, id: string) => ["kg", project, "entity", id] as const,
  relation: (project: string, id: string) => ["kg", project, "relation", id] as const,
  search: (project: string, query: string, kinds: readonly string[]) => ["kg", project, "entity-search", query, ...kinds] as const,
  setup: (project: string) => ["kg", project, "entity-setup"] as const,
};

export const entityGraphQuery = (api: ApiSource, project: string, limit: number, code = false) =>
  queryOptions({
    queryKey: entityKeys.graph(project, limit, code),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/kg/{project}/entity-graph", { params: { path: { project }, query: { limit, code } }, signal })),
    staleTime: 60_000,
    // A new limit keeps the last graph on screen until its answer comes.
    placeholderData: (previous) => previous,
  });

export const entityAroundQuery = (api: ApiSource, project: string, id: string, depth: number, limit: number, code = false) =>
  queryOptions({
    queryKey: entityKeys.around(project, id, depth, limit, code),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/kg/{project}/entity-graph/around", {
          params: { path: { project }, query: { id, depth, limit, code } },
          signal,
        }),
      ),
    staleTime: 60_000,
    placeholderData: (previous, query) => (query && query.queryKey[3] === id ? previous : undefined),
  });

export const entityDetailQuery = (api: ApiSource, project: string, id: string) =>
  queryOptions({
    queryKey: entityKeys.entity(project, id),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/kg/{project}/entity", { params: { path: { project }, query: { id } }, signal })),
  });

export const relationDetailQuery = (api: ApiSource, project: string, id: string) =>
  queryOptions({
    queryKey: entityKeys.relation(project, id),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/kg/{project}/relation", { params: { path: { project }, query: { id } }, signal })),
  });

export const entitySearchQuery = (api: ApiSource, project: string, query: string, kinds: readonly string[]) =>
  queryOptions({
    queryKey: entityKeys.search(project, query, kinds),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/kg/{project}/nodes", { params: { path: { project }, query: { q: query, kind: [...kinds] } }, signal })),
  });

export const entitySetupQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: entityKeys.setup(project),
    queryFn: ({ signal }) => call(api().GET("/v1/kg/{project}/entities/setup", { params: { path: { project } }, signal })),
    refetchInterval: (query) => (query.state.data?.building ? 10_000 : false),
  });
