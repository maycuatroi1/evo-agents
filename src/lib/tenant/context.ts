import { AsyncLocalStorage } from "node:async_hooks";
import type { OrgStatus } from "./host";

// The organization a piece of work runs for. A request gets it from its host (the middleware resolves it, and
// src/lib/tenant/request.ts reads it back); a background worker or a script enters it explicitly with runInOrg for
// each organization it serves. Outside both, there is no organization and db() refuses to run.

/** An organization's record in the control plane's directory: where its data lives and what it is on the hub. */
export interface Org {
  id: string;
  slug: string;
  name: string;
  status: OrgStatus;
  /** The organization's own database, as its own role reaches it: opened from the control plane, where it is sealed
   * under the organization's key; empty until the database is made. Nothing else in the app connects to it. */
  databaseUrl: string;
  /** The organization's media bucket. */
  bucket: string;
  /** The organization's hub app (the one its people's hub sessions come from). */
  hubApp: string;
  /** The organization's hub project, once the platform has made it. */
  hubProject: string | null;
  /** The access key whose policy reaches the organization's bucket alone: its media is read, written and presigned
   * with it. Absent for an organization brought in with a bucket of its own, which the platform's keys reach. */
  bucketKey?: { accessKeyId: string; secretAccessKey: string } | null;
  /** The organization's data key, unwrapped: its secrets are sealed under it (src/lib/tenant/keys.ts). */
  dataKey?: Buffer | null;
  /** The secret of the organization's hub app, which signs its people's hub session exchanges. */
  hubAppSecret?: string | null;
  /** The secret the hub signs the organization's project webhooks with. */
  webhookSecret?: string | null;
  /** Whether its connectors without a key of their own call with the platform's keys, and the USD a month they may. */
  platformKeys?: { on: boolean; capUsd: number };
}

export class NoOrgContextError extends Error {
  constructor(what = "the database") {
    super(`${what} was reached outside an organization's context`);
    this.name = "NoOrgContextError";
  }
}

const g = globalThis as unknown as { __wsOrgContext?: AsyncLocalStorage<Org> };
// One store per process: the middleware's bundle and the server's may load this module twice.
const store = (g.__wsOrgContext ??= new AsyncLocalStorage<Org>());

/** Run `fn` for `org`: every db(), bucket() and org read inside it, awaited or not, is that organization's. */
export function runInOrg<T>(org: Org, fn: () => T): T {
  return store.run(org, fn);
}

/** The organization entered with runInOrg, if any. */
export function enteredOrg(): Org | undefined {
  return store.getStore();
}
