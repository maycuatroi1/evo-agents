import { queryOptions } from "@tanstack/react-query";

import { call } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

import { CURATOR_IDLE_MS, curatorKeys } from "./queries";

type Schemas = components["schemas"];
export type Evolution = Schemas["EvolveView"];
const EVOLUTION_STATES = ["queued", "running", "done", "failed"] as const;
export type EvolutionState = (typeof EVOLUTION_STATES)[number];

export function isEvolutionState(state: string): state is EvolutionState {
  return (EVOLUTION_STATES as readonly string[]).includes(state);
}

export const EVOLUTIONS_LISTED = 10;

export const evolveKeys = {
  list: (project: string) => [...curatorKeys.all(project), "evolve"] as const,
};

export const evolutionsQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: evolveKeys.list(project),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/projects/{project}/curator/evolve", {
          params: { path: { project }, query: { limit: EVOLUTIONS_LISTED } },
          signal,
        }),
      ),
    refetchInterval: CURATOR_IDLE_MS,
  });

export function evolutionSubject(item: Evolution): string {
  if (item.target === "agent_config") return item.agent ?? "";
  const paths = item.paths.length > 0 ? `: ${item.paths.join(", ")}` : "";
  return `${item.repo ?? ""}${paths}`;
}
