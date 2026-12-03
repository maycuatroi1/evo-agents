import { drizzle } from "drizzle-orm/node-postgres";
import type { Pool, PoolClient } from "pg";
import { enteredOrg, type Org } from "@/lib/tenant/context";
import { pendingRequestOrg } from "@/lib/tenant/request";
import { orgPools } from "./pools";
import * as schema from "./schema";

// Every database the app reads is an organization's: db() is the one of the organization the code runs for (entered
// with runInOrg, else the request's, from its host), and there is no default database to fall back on.

/** The organization's database. */
export function orgDb(org: Pick<Org, "slug" | "databaseUrl">) {
  return drizzle(orgPools().get(org), { schema });
}

export type Db = ReturnType<typeof orgDb>;
/** A transaction of `Db`: what a helper that runs inside or outside one takes. */
export type Tx = Parameters<Parameters<Db["transaction"]>[0]>[0];

/** Stands in for the request's organization's pool until the request's headers are read: every query and every
 * transaction's connection go to that organization's pool. Its class name holds "Pool" so drizzle runs a
 * transaction on a connection of its own, as it does on a pg Pool. */
export class RequestOrgPool {
  constructor(private readonly org: Promise<Pick<Org, "slug" | "databaseUrl">>) {}

  private pool(): Promise<Pool> {
    return this.org.then((o) => orgPools().get(o));
  }

  query(...args: unknown[]): Promise<unknown> {
    return this.pool().then((p) => (p.query as (...a: unknown[]) => Promise<unknown>)(...args));
  }

  connect(): Promise<PoolClient> {
    return this.pool().then((p) => p.connect());
  }
}

/** The database of the organization this code runs for. Throws outside any organization: a worker or a script that
 * forgot runInOrg, or a request on the root domain. */
export function db(): Db {
  const org = enteredOrg();
  if (org) return orgDb(org);
  return drizzle(new RequestOrgPool(pendingRequestOrg()) as unknown as Pool, { schema });
}
