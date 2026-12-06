import { queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

export type WorkerShares = components["schemas"]["WorkerShares"];

export const DOCTOR_FRESH_MS = 48 * 3600 * 1000;

export const workerSharesKey = ["workers", "shares"] as const;

export const workerSharesQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: workerSharesKey,
    queryFn: ({ signal }) => call(api().GET("/v1/org/workers", { signal })),
    refetchInterval: 60_000,
  });

export type DoctorVerdict = { state: "none" } | { state: "stale"; at: string } | { state: "high"; count: number } | { state: "ok" };

export function doctorVerdict(entry: Pick<WorkerShares, "doctor_at" | "doctor_high">, now: number | null): DoctorVerdict {
  if (!entry.doctor_at) return { state: "none" };
  if (now !== null && now - new Date(entry.doctor_at).getTime() > DOCTOR_FRESH_MS) return { state: "stale", at: entry.doctor_at };
  if (entry.doctor_high) return { state: "high", count: entry.doctor_high };
  return { state: "ok" };
}

// Writes, each with the session's X-Evo-CSRF header.

export async function addWorkerUnit(api: ApiClient, id: number, slug: string): Promise<WorkerShares> {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/org/workers/{worker_id}/units/{slug}", { params: { path: { worker_id: id, slug } }, headers }));
}

export async function removeWorkerUnit(api: ApiClient, id: number, slug: string): Promise<WorkerShares> {
  const headers = await csrfHeaders(api);
  return call(api.DELETE("/v1/org/workers/{worker_id}/units/{slug}", { params: { path: { worker_id: id, slug } }, headers }));
}
