import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";

import type { Worker } from "./queries";

export type WorkerUpdate = components["schemas"]["WorkerUpdate"];

export async function updateWorker(api: ApiClient, id: number, body: WorkerUpdate): Promise<Worker> {
  const headers = await csrfHeaders(api);
  return call(api.PATCH("/v1/workers/{worker_id}", { params: { path: { worker_id: id } }, body, headers }));
}

export async function setUpdateNow(api: ApiClient, id: number, ask: boolean): Promise<Worker> {
  const headers = await csrfHeaders(api);
  const params = { path: { worker_id: id } };
  if (ask) return call(api.POST("/v1/workers/{worker_id}/update-now", { params, headers }));
  return call(api.POST("/v1/workers/{worker_id}/update-now/cancel", { params, headers }));
}

export async function setBrowserInstall(api: ApiClient, id: number, ask: boolean): Promise<Worker> {
  const headers = await csrfHeaders(api);
  const params = { path: { worker_id: id } };
  if (ask) return call(api.POST("/v1/workers/{worker_id}/browser-install", { params, headers }));
  return call(api.POST("/v1/workers/{worker_id}/browser-install/cancel", { params, headers }));
}
