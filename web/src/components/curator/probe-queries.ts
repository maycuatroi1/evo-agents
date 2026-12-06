import { queryOptions } from "@tanstack/react-query";

import { call } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

import { CURATOR_IDLE_MS, curatorKeys } from "./queries";

type Schemas = components["schemas"];
export type Probe = Schemas["Probe"];
export type ProbeWeekly = Schemas["ProbeWeekly"];
export type ProbeWeek = Schemas["ProbeWeek"];
export type ProbeWeekResult = Schemas["ProbeWeekResult"];
export type ProbeArmCount = Schemas["ProbeArmCount"];
export type ProbeFix = Schemas["ProbeFix"];
export type ProbeUnprobed = Schemas["ProbeUnprobed"];
export type ProbeStatus = ProbeWeekResult["status"];

export const PROBE_WEEKS = 8;
export const PROBES_LISTED = 200;

export const probeKeys = {
  report: (project: string, weeks: number) => [...curatorKeys.all(project), "probe-report", weeks] as const,
  list: (project: string, change: number | null) => [...curatorKeys.all(project), "probes", change] as const,
};

export const probeReportQuery = (api: ApiSource, project: string, weeks = PROBE_WEEKS) =>
  queryOptions({
    queryKey: probeKeys.report(project, weeks),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/curator/probe-report", { params: { path: { project }, query: { weeks } }, signal })),
    refetchInterval: CURATOR_IDLE_MS,
  });

export const probesQuery = (api: ApiSource, project: string, change: number | null = null) =>
  queryOptions({
    queryKey: probeKeys.list(project, change),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/projects/{project}/curator/probes", {
          params: { path: { project }, query: { limit: PROBES_LISTED, ...(change === null ? {} : { change }) } },
          signal,
        }),
      ),
    refetchInterval: CURATOR_IDLE_MS,
  });
