import { queryOptions } from "@tanstack/react-query";
import type { Route } from "next";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { MachineRange } from "@/lib/machine-page";
import type { ApiSource } from "@/lib/queries";

/**
 * What the workers pages read and write (docs/workers.md). A member sees their own workers; a hub admin sees every
 * worker and may drain or revoke any of them, but only the owner undrains one, changes its settings or sets who may
 * dispatch to it. Another member's worker answers 404, the same as an id the hub never gave out.
 */
type Schemas = components["schemas"];
export type Worker = Schemas["Worker"];
export type Pairing = Schemas["Pairing"];
export type PairingState = Schemas["PairingState"];
export type PairingRequest = Schemas["PairingRequest"];
export type Pool = Schemas["Pool"];
export type PoolNode = Schemas["PoolNode"];
export type PoolRequest = Schemas["PoolRequest"];
export type PoolUpdate = Schemas["PoolUpdate"];
export type JoinToken = Schemas["JoinToken"];
export type IssuedJoinToken = Schemas["IssuedJoinToken"];
export type JoinTokenRequest = Schemas["JoinTokenRequest"];
export type Machine = Schemas["Machine"];
export type Machines = Schemas["Machines"];
export type MachineState = Machine["states"][number];
export type MachineWorkerNeed = Schemas["MachineWorkerNeed"];
export type MachineDetail = Schemas["MachineDetail"];

/** The list and a worker's page poll the hub this often, so a heartbeat or a drain shows within seconds. */
export const WORKERS_REFRESH_MS = 10_000;
/** A pairing is asked about this often while its code waits for a machine. */
export const PAIRING_POLL_MS = 2_000;

/** `workers.WORKER_NAME` and `workers.LABEL` of the API. */
export const WORKER_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;
export const LABEL = /^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$/;
export const MAX_LABELS = 16;
export const MIN_SLOTS = 1;
/** `runs.MAX_SLOTS` of the hub: the most runs a worker holds at once. */
export const MAX_SLOTS = 16;

export const workerKeys = {
  all: ["workers"] as const,
  list: ["workers", "list"] as const,
  machines: ["workers", "machines"] as const,
  machine: (key: string, range: MachineRange, worker?: number) =>
    ["workers", "machines", "one", key, range, worker ?? null] as const,
  one: (id: number) => ["workers", "one", id] as const,
  pairing: (id: number) => ["workers", "pairing", id] as const,
  pools: ["workers", "pools"] as const,
  pool: (name: string) => ["workers", "pools", "one", name.toLowerCase()] as const,
  tokens: (name: string) => ["workers", "pools", "tokens", name.toLowerCase()] as const,
};

/** Every worker the visitor may see (revoked ones included by default, omitted in the shell's fleet summary). */
export const workersQuery = (api: ApiSource, revoked = true) =>
  queryOptions({
    queryKey: revoked ? workerKeys.list : ([...workerKeys.list, "live"] as const),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/workers", { ...(revoked ? { params: { query: { revoked: true } } } : {}), signal })),
    refetchInterval: WORKERS_REFRESH_MS,
  });

/**
 * The machines the visitor's listed workers run on (GET /v1/machines, docs/workers.md), those that need a person first,
 * with what needs one. Under `workerKeys.all`, so a write to a worker reloads it too.
 */
export const machinesQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: workerKeys.machines,
    queryFn: ({ signal }) => call(api().GET("/v1/machines", { signal })),
    refetchInterval: WORKERS_REFRESH_MS,
  });

/**
 * One machine (GET /v1/machines/{key}): its figures, its workers, its samples over `range` bucketed by the hub, and
 * the heartbeat of the last 24 hours from the minutes the hub recorded. With `worker`, the heartbeat is that worker's
 * own minutes (the worker page); the hub answers 404 for a worker of another machine.
 */
export const machineQuery = (api: ApiSource, key: string, range: MachineRange, worker?: number) =>
  queryOptions({
    queryKey: workerKeys.machine(key, range, worker),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/machines/{key}", {
          params: { path: { key }, query: { range, ...(worker === undefined ? {} : { worker }) } },
          signal,
        }),
      ),
    refetchInterval: WORKERS_REFRESH_MS,
  });

export const workerQuery = (api: ApiSource, id: number) =>
  queryOptions({
    queryKey: workerKeys.one(id),
    queryFn: ({ signal }) => call(api().GET("/v1/workers/{worker_id}", { params: { path: { worker_id: id } }, signal })),
    refetchInterval: WORKERS_REFRESH_MS,
  });

/** A pairing, asked about until a machine joins with its code, or the code expires or locks. */
export const pairingQuery = (api: ApiSource, id: number) =>
  queryOptions({
    queryKey: workerKeys.pairing(id),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/workers/pairings/{pairing_id}", { params: { path: { pairing_id: id } }, signal })),
    refetchInterval: (query) => (query.state.data && query.state.data.status !== "waiting" ? false : PAIRING_POLL_MS),
    refetchIntervalInBackground: true, // the machine may join while the person is in a terminal window
  });

/**
 * The visitor's own pools (docs/workers.md, Pools), each with its nodes that are not revoked. Another member's pool is
 * never listed, and answers 404 by name, the same as a name no pool has.
 */
export const poolsQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: workerKeys.pools,
    queryFn: ({ signal }) => call(api().GET("/v1/worker-pools", { signal })),
    refetchInterval: WORKERS_REFRESH_MS,
  });

export const poolQuery = (api: ApiSource, name: string) =>
  queryOptions({
    queryKey: workerKeys.pool(name),
    queryFn: ({ signal }) => call(api().GET("/v1/worker-pools/{name}", { params: { path: { name } }, signal })),
    refetchInterval: WORKERS_REFRESH_MS,
  });

/** A pool's join tokens, newest first: the hub shows their state and uses, never the token itself. */
export const poolTokensQuery = (api: ApiSource, name: string) =>
  queryOptions({
    queryKey: workerKeys.tokens(name),
    queryFn: ({ signal }) => call(api().GET("/v1/worker-pools/{name}/tokens", { params: { path: { name } }, signal })),
    refetchInterval: 30_000,
  });

// Writes, each with the session's X-Evo-CSRF header.

export async function createPool(api: ApiClient, body: PoolRequest): Promise<Pool> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/worker-pools", { body, headers }));
}

export async function updatePool(api: ApiClient, name: string, body: PoolUpdate): Promise<Pool> {
  const headers = await csrfHeaders(api);
  return call(api.PATCH("/v1/worker-pools/{name}", { params: { path: { name } }, body, headers }));
}

/** A new join token of the pool: the answer holds the token itself, the one time the hub shows it. */
export async function createJoinToken(api: ApiClient, name: string, body: JoinTokenRequest): Promise<IssuedJoinToken> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/worker-pools/{name}/tokens", { params: { path: { name } }, body, headers }));
}

export async function revokeJoinToken(api: ApiClient, name: string, id: number): Promise<JoinToken> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/worker-pools/{name}/tokens/{token_id}/revoke", { params: { path: { name, token_id: id } }, headers }));
}

export async function createPairing(api: ApiClient, body: PairingRequest): Promise<Pairing> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/workers/pairings", { body, headers }));
}

export type WorkerAction = "drain" | "undrain" | "revoke";

export async function changeWorker(api: ApiClient, id: number, action: WorkerAction): Promise<Worker> {
  const headers = await csrfHeaders(api);
  const params = { path: { worker_id: id } };
  if (action === "drain") return call(api.POST("/v1/workers/{worker_id}/drain", { params, headers }));
  if (action === "undrain") return call(api.POST("/v1/workers/{worker_id}/undrain", { params, headers }));
  return call(api.POST("/v1/workers/{worker_id}/revoke", { params, headers }));
}

/** Who may hand a worker its runs: `any` credential of its owner, or only a dispatch made on the web (`web`). */
export type DispatchFrom = Worker["dispatch_from"];

/**
 * Set who may hand the worker its runs. The hub takes this from the owner's web session only: a machine token gets
 * 403, so a token that leaked cannot open the worker again.
 */
export async function setDispatchFrom(api: ApiClient, id: number, value: DispatchFrom): Promise<Worker> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/workers/{worker_id}/dispatch-from", { params: { path: { worker_id: id } }, body: { value }, headers }));
}

/** A worker id as the API accepts it: a positive bigint written in digits; null for anything else. */
export function parseWorkerId(text: string): number | null {
  if (!/^[1-9][0-9]{0,18}$/.test(text)) return null;
  const id = Number(text);
  return Number.isSafeInteger(id) ? id : null;
}

export const WORKERS_HREF = "/workers" as Route;

export function workerHref(id: number): Route {
  return `/workers/${id}` as Route;
}

/** A machine's page (plan worker-machine-health, step 5), by its key. */
export function machineHref(key: string): Route {
  return `/workers/machines/${encodeURIComponent(key)}` as Route;
}

export const POOLS_HREF = "/workers/pools" as Route;

export function poolHref(name: string): Route {
  return `/workers/pools/${encodeURIComponent(name)}` as Route;
}
