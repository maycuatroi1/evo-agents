import { Pool } from "pg";
import type { Org } from "@/lib/tenant/context";

// One small connection pool per organization, opened at its first query and closed once it has been idle a while,
// so many organizations on one Postgres stay under its connection ceiling: each holds at most ORG_POOL_MAX
// connections (3 by default) while busy and none once idle.

export interface PoolLike {
  readonly totalCount: number;
  readonly idleCount: number;
  readonly waitingCount: number;
  end(): Promise<void>;
}

interface Entry<P> {
  pool: P;
  url: string;
  lastUsed: number;
}

export interface PoolOptions {
  max: number;
  /** A connection idle this long is closed by pg itself. */
  idleConnectionMs: number;
  /** A pool unused this long is ended and forgotten. */
  idlePoolMs: number;
}

export function poolOptions(env: Record<string, string | undefined> = process.env): PoolOptions {
  const max = Number(env.ORG_POOL_MAX);
  return { max: Number.isInteger(max) && max > 0 && max <= 20 ? max : 3, idleConnectionMs: 10_000, idlePoolMs: 5 * 60_000 };
}

export class OrgPools<P extends PoolLike> {
  private readonly pools = new Map<string, Entry<P>>();

  constructor(
    private readonly make: (url: string, opts: PoolOptions) => P,
    readonly opts: PoolOptions = poolOptions(),
    private readonly now: () => number = Date.now,
  ) {}

  /** The organization's pool, opened on first use and reopened when its database moved. */
  get(org: Pick<Org, "slug" | "databaseUrl">): P {
    if (!org.databaseUrl) throw new Error(`${org.slug} has no database yet`);
    let e = this.pools.get(org.slug);
    if (e && e.url !== org.databaseUrl) {
      this.pools.delete(org.slug);
      void e.pool.end().catch(() => undefined);
      e = undefined;
    }
    if (!e) {
      e = { pool: this.make(org.databaseUrl, this.opts), url: org.databaseUrl, lastUsed: this.now() };
      this.pools.set(org.slug, e);
    }
    e.lastUsed = this.now();
    return e.pool;
  }

  /** The organizations with an open pool. */
  open(): string[] {
    return [...this.pools.keys()];
  }

  /** End the pools unused for idlePoolMs with no connection in use and nobody waiting for one. */
  async sweep(): Promise<string[]> {
    const closed: string[] = [];
    for (const [slug, e] of this.pools) {
      const busy = e.pool.waitingCount > 0 || e.pool.totalCount > e.pool.idleCount;
      if (busy || this.now() - e.lastUsed < this.opts.idlePoolMs) continue;
      this.pools.delete(slug);
      closed.push(slug);
      await e.pool.end().catch(() => undefined);
    }
    return closed;
  }

  /** End one organization's pool (it was suspended or moved), or every pool (a script on its way out). */
  async close(slug?: string): Promise<void> {
    for (const [s, e] of [...this.pools]) {
      if (slug && s !== slug) continue;
      this.pools.delete(s);
      await e.pool.end().catch(() => undefined);
    }
  }
}

const g = globalThis as unknown as { __wsOrgPools?: OrgPools<Pool>; __wsOrgPoolSweep?: ReturnType<typeof setInterval> };

/** The process's pools of organizations' databases. */
export function orgPools(): OrgPools<Pool> {
  if (!g.__wsOrgPools) {
    const pools = new OrgPools((url, o) => new Pool({ connectionString: url, max: o.max, idleTimeoutMillis: o.idleConnectionMs, allowExitOnIdle: true }));
    g.__wsOrgPools = pools;
    g.__wsOrgPoolSweep = setInterval(() => void pools.sweep(), 60_000);
    g.__wsOrgPoolSweep.unref?.();
  }
  return g.__wsOrgPools;
}
