import { queryOptions } from "@tanstack/react-query";

import { call } from "@/lib/api/client";
import type { ApiSource } from "@/lib/queries";

import type { ReviewFilter } from "./routes";
import { GROUP_SHOWN, type Hops, type KgBuilds } from "./types";

export const BUILDS_SHOWN = 20;
export const ACTIVE_REFRESH = 5_000;

export const kgKeys = {
  all: (project: string) => ["kg", project] as const,
  builds: (project: string) => ["kg", project, "builds"] as const,
  failedBuilds: (project: string) => ["kg", project, "builds", "failed"] as const,
  graph: (project: string) => ["kg", project, "graph"] as const,
  search: (project: string, query: string, kind: string, graph = "") =>
    graph ? (["kg", project, "search", query, kind, graph] as const) : (["kg", project, "search", query, kind] as const),
  graphs: (project: string) => ["kg", project, "graphs"] as const,
  node: (project: string, id: string) => ["kg", project, "node", id] as const,
  neighbourhood: (project: string, id: string, hops: Hops, grouping?: Grouping) =>
    grouping
      ? (["kg", project, "neighbourhood", id, hops, grouping.group, ...openKeys(grouping)] as const)
      : (["kg", project, "neighbourhood", id, hops] as const),
  shape: (project: string) => ["kg", project, "shape"] as const,
  clusterSummary: (project: string) => ["kg", project, "clusters", "summary"] as const,
  cluster: (project: string, id: string) => ["kg", project, "cluster", id] as const,
  review: (project: string) => ["kg", project, "review"] as const,
  reviewList: (project: string, filter: ReviewFilter) =>
    ["kg", project, "review", filter.rule ?? "", filter.cluster ?? "", filter.state ?? "open"] as const,
  decisions: (project: string) => ["kg", project, "decisions"] as const,
};

export type Grouping = { group: number; open: readonly string[] };

export const NODE_PAGE_GROUPING: Grouping = { group: GROUP_SHOWN, open: [] };

export function openKeys(grouping: Grouping): string[] {
  return [...new Set(grouping.open)].sort();
}

export function buildsActive(data: KgBuilds | undefined): boolean {
  if (!data) return false;
  return data.jobs.length > 0 || data.builds.some((build) => build.status === "queued" || build.status === "running");
}

export const kgBuildsQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: kgKeys.builds(project),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/kg/{project}/builds", {
          params: { path: { project }, query: { limit: BUILDS_SHOWN } },
          signal,
        }),
      ),
    refetchInterval: (query) => (buildsActive(query.state.data) ? ACTIVE_REFRESH : false),
  });

export const BUILD_HISTORY_ID = "build-history";

export type BuildFilter = "all" | "failed";

export function parseBuildFilter(value: string | string[] | null | undefined): BuildFilter {
  const text = Array.isArray(value) ? value[0] : value;
  return text === "failed" ? "failed" : "all";
}

export const kgFailedBuildsQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: kgKeys.failedBuilds(project),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/kg/{project}/builds", {
          params: { path: { project }, query: { limit: BUILDS_SHOWN, status: "failed" } },
          signal,
        }),
      ),
  });

export const kgGraphQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: kgKeys.graph(project),
    queryFn: ({ signal }) => call(api().GET("/v1/kg/{project}/graph", { params: { path: { project } }, signal })),
    staleTime: 60_000,
  });

export const kgSearchQuery = (api: ApiSource, project: string, query: string, kind: string, graph = "") =>
  queryOptions({
    queryKey: kgKeys.search(project, query, kind, graph),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/kg/{project}/nodes", {
          params: {
            path: { project },
            query: { q: query, ...(kind ? { kind: [kind] } : {}), ...(graph ? { graph } : {}) },
          },
          signal,
        }),
      ),
  });

export const kgGraphsQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: kgKeys.graphs(project),
    queryFn: ({ signal }) => call(api().GET("/v1/kg/{project}/graphs", { params: { path: { project } }, signal })),
    staleTime: 60_000,
  });

export const kgNodeQuery = (api: ApiSource, project: string, id: string) =>
  queryOptions({
    queryKey: kgKeys.node(project, id),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/kg/{project}/node", { params: { path: { project }, query: { id } }, signal })),
  });

export const kgNeighbourhoodQuery = (api: ApiSource, project: string, id: string, hops: Hops, grouping?: Grouping) =>
  queryOptions({
    queryKey: kgKeys.neighbourhood(project, id, hops, grouping),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/kg/{project}/neighbourhood", {
          params: {
            path: { project },
            query: grouping ? { id, hops, group: grouping.group, open: openKeys(grouping) } : { id, hops },
          },
          signal,
        }),
      ),
    placeholderData: (previous, query) =>
      query && query.queryKey[3] === id && query.queryKey[4] === hops ? previous : undefined,
  });

export const kgShapeQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: kgKeys.shape(project),
    queryFn: ({ signal }) => call(api().GET("/v1/kg/{project}/shape", { params: { path: { project } }, signal })),
  });

export const kgClusterSummaryQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: kgKeys.clusterSummary(project),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/kg/{project}/clusters", { params: { path: { project }, query: { nodes: false } }, signal })),
    staleTime: 60_000,
  });

export const kgClusterQuery = (api: ApiSource, project: string, id: string) =>
  queryOptions({
    queryKey: kgKeys.cluster(project, id),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/kg/{project}/cluster", { params: { path: { project }, query: { id } }, signal })),
  });

export const MAX_QUERY = 200;
export function cleanQuery(value: string | string[] | undefined): string {
  const text = Array.isArray(value) ? (value[0] ?? "") : (value ?? "");
  return text.trim().slice(0, MAX_QUERY);
}

export function parseHops(value: string | string[] | undefined): Hops {
  const text = Array.isArray(value) ? value[0] : value;
  return text === "1" ? 1 : 2;
}
