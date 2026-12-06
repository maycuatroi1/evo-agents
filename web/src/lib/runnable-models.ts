import { queryOptions } from "@tanstack/react-query";

import { call } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";
import type { RequestedRuntime } from "@/lib/runtimes";

export type RunnableModel = components["schemas"]["RunnableModel"];

export const runnableModelKeys = {
  all: ["runnable-models"] as const,
  project: (project: string) => ["runnable-models", project] as const,
};

export const runnableModelsQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: runnableModelKeys.project(project),
    queryFn: ({ signal }) => call(api().GET("/v1/projects/{project}/runnable-models", { params: { path: { project } }, signal })),
    staleTime: 30_000,
  });

export function modelsFor(models: readonly RunnableModel[], runtime: RequestedRuntime): RunnableModel[] {
  return runtime === "any" ? [...models] : models.filter((model) => model.runtimes.includes(runtime));
}

export function byPrefix(models: readonly RunnableModel[]): { prefix: string; models: RunnableModel[] }[] {
  const groups = new Map<string, RunnableModel[]>();
  for (const model of models) groups.set(model.prefix, [...(groups.get(model.prefix) ?? []), model]);
  return [...groups].map(([prefix, listed]) => ({ prefix, models: listed }));
}
