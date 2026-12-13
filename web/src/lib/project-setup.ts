import { queryOptions } from "@tanstack/react-query";

import { call } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

export type ProjectSetup = components["schemas"]["ProjectSetup"];
export type SetupFeature = components["schemas"]["FeatureSetup"]["id"];

export const PLUGIN_SETUP: Readonly<Record<string, SetupFeature>> = { srs: "srs" };

export const projectSetupQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: ["projects", project, "setup"],
    queryFn: ({ signal }) => call(api().GET("/v1/projects/{project}/setup", { params: { path: { project } }, signal })),
    staleTime: 60_000,
  });

export function setupReady(setup: ProjectSetup | undefined, id: SetupFeature | undefined): boolean {
  if (!setup || !id) return true;
  return setup.features.find((feature) => feature.id === id)?.ready ?? true;
}
