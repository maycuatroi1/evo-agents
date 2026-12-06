import { queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";

export type ApiSource = () => ApiClient;

export const queryKeys = {
  whoami: ["auth", "whoami"] as const,
  projects: ["projects"] as const,
  project: (name: string) => ["projects", name] as const,
  overview: ["me", "overview"] as const,
};

export const whoamiQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: queryKeys.whoami,
    queryFn: ({ signal }) => call(api().GET("/v1/auth/whoami", { signal })),
  });

export const projectsQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: queryKeys.projects,
    queryFn: ({ signal }) => call(api().GET("/v1/projects", { signal })),
  });

export const projectQuery = (api: ApiSource, name: string) =>
  queryOptions({
    queryKey: queryKeys.project(name),
    queryFn: ({ signal }) => call(api().GET("/v1/projects/{project}", { params: { path: { project: name } }, signal })),
  });

export const overviewQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: queryKeys.overview,
    queryFn: ({ signal }) => call(api().GET("/v1/me/overview", { signal })),
  });

export const PROJECT_NAME = /^[a-z0-9][a-z0-9-]{0,99}$/;
