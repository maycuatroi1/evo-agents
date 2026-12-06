import { queryOptions } from "@tanstack/react-query";
import type { Route } from "next";

import { projectHref } from "@/components/shell/nav";
import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

type Schemas = components["schemas"];
export type CronJob = Schemas["CronJobOut"];
export type CronFire = Schemas["CronFireOut"];
export type CronJobPut = Schemas["CronJobPut"];
export type CronKind = CronJob["kind"];
export type FireOutcome = NonNullable<CronFire["outcome"]>;
export type CronCard = Schemas["CronCard"];

export const CRON_KINDS = ["agent", "plan", "command"] as const satisfies readonly CronKind[];
export const FIRE_OUTCOMES = ["started", "busy", "missed", "refused", "quiet"] as const satisfies readonly FireOutcome[];
export const CRON_REFRESH_MS = 30_000;
export const FIRES_SHOWN = 100;

export const cronKeys = {
  all: (project: string) => ["projects", project, "cron-jobs"] as const,
  list: (project: string) => ["projects", project, "cron-jobs", "list"] as const,
  fires: (project: string, name: string) => ["projects", project, "cron-jobs", "fires", name] as const,
};

export const cronJobsQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: cronKeys.list(project),
    queryFn: ({ signal }) => call(api().GET("/v1/projects/{project}/cron-jobs", { params: { path: { project } }, signal })),
    refetchInterval: CRON_REFRESH_MS,
  });

export const cronFiresQuery = (api: ApiSource, project: string, name: string) =>
  queryOptions({
    queryKey: cronKeys.fires(project, name),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/projects/{project}/cron-jobs/{name}/fires", {
          params: { path: { project, name }, query: { limit: FIRES_SHOWN } },
          signal,
        }),
      ),
    refetchInterval: CRON_REFRESH_MS,
  });

export function cronJobsHref(project: string): Route {
  return projectHref(project, "cron-jobs");
}

export function cronRunHref(project: string, run: number): Route {
  return projectHref(project, `runs/${run}`);
}

export async function putCronJob(api: ApiClient, project: string, name: string, body: CronJobPut) {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/projects/{project}/cron-jobs/{name}", { params: { path: { project, name } }, body, headers }));
}

export async function pauseCronJob(api: ApiClient, project: string, name: string, reason: string | null) {
  const headers = await csrfHeaders(api);
  return call(
    api.POST("/v1/projects/{project}/cron-jobs/{name}/pause", { params: { path: { project, name } }, body: { reason }, headers }),
  );
}

export async function resumeCronJob(api: ApiClient, project: string, name: string) {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/cron-jobs/{name}/resume", { params: { path: { project, name } }, headers }));
}

export async function runCronJob(api: ApiClient, project: string, name: string) {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/cron-jobs/{name}/run", { params: { path: { project, name } }, headers }));
}

export async function deleteCronJob(api: ApiClient, project: string, name: string) {
  const headers = await csrfHeaders(api);
  return call(api.DELETE("/v1/projects/{project}/cron-jobs/{name}", { params: { path: { project, name } }, headers }));
}

export async function acceptCronOffer(api: ApiClient, chatId: number, offerId: number) {
  const headers = await csrfHeaders(api);
  return call(
    api.POST("/v1/chats/{chat_id}/cron-offers/{offer_id}/create", { params: { path: { chat_id: chatId, offer_id: offerId } }, headers }),
  );
}

export async function dismissCronOffer(api: ApiClient, chatId: number, offerId: number, job: string | null = null) {
  const headers = await csrfHeaders(api);
  return call(
    api.POST("/v1/chats/{chat_id}/cron-offers/{offer_id}/dismiss", {
      params: { path: { chat_id: chatId, offer_id: offerId } },
      body: { job },
      headers,
    }),
  );
}
