import { keepPreviousData, queryOptions } from "@tanstack/react-query";

import { runKeys } from "@/components/runs/queries";
import { call } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

type Schemas = components["schemas"];
export type RunStats = Schemas["RunStats"];
export type RunDay = Schemas["RunDay"];
export type RunFigures = Schemas["RunFigures"];

export const INSIGHT_RANGES = [7, 30, 90] as const;
export type InsightRange = (typeof INSIGHT_RANGES)[number];
export const DEFAULT_RANGE: InsightRange = 30;

export function readRange(value: string | string[] | null | undefined): InsightRange {
  const text = Array.isArray(value) ? value[0] : value;
  const days = Number(text);
  return (INSIGHT_RANGES as readonly number[]).includes(days) ? (days as InsightRange) : DEFAULT_RANGE;
}

export function rangeSearch(range: InsightRange): string {
  return range === DEFAULT_RANGE ? "" : `?days=${range}`;
}

export const statsKey = (project: string, range: InsightRange) => [...runKeys.all(project), "stats", range] as const;

export const runStatsQuery = (api: ApiSource, project: string, range: InsightRange) =>
  queryOptions({
    queryKey: statsKey(project, range),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/runs/stats", { params: { path: { project }, query: { days: range } }, signal })),
    placeholderData: keepPreviousData,
  });
