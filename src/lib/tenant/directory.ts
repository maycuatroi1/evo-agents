import { eq, inArray } from "drizzle-orm";
import type { ControlDb } from "@/db/control/client";
import { orgs } from "@/db/control/schema";
import type { Org } from "./context";
import { SERVED, type OrgStatus } from "./host";

// The control plane's directory of organizations, as the app reads it: by slug for a request, by status for the
// workers and the scripts that go over every organization.

export interface Directory {
  bySlug(slug: string): Promise<Org | null>;
  withStatus(statuses: readonly OrgStatus[]): Promise<Org[]>;
}

const columns = {
  id: orgs.id,
  slug: orgs.slug,
  name: orgs.name,
  status: orgs.status,
  databaseUrl: orgs.databaseUrl,
  bucket: orgs.bucket,
  hubApp: orgs.hubApp,
  hubProject: orgs.hubProject,
};

export function pgDirectory(d: ControlDb): Directory {
  return {
    async bySlug(slug) {
      const [row] = await d.select(columns).from(orgs).where(eq(orgs.slug, slug));
      return row ?? null;
    },
    async withStatus(statuses) {
      return d.select(columns).from(orgs).where(inArray(orgs.status, [...statuses])).orderBy(orgs.slug);
    },
  };
}

/** A directory whose lookups by slug are kept `ttlMs`, so a request does not read the control plane at every query.
 * A suspension reaches every replica within `ttlMs`; forget() makes it immediate on this one. */
export function cachedDirectory(inner: Directory, ttlMs = 10_000, now: () => number = Date.now): Directory & { forget(slug?: string): void } {
  const cache = new Map<string, { at: number; org: Promise<Org | null> }>();
  return {
    bySlug(slug) {
      const hit = cache.get(slug);
      if (hit && now() - hit.at < ttlMs) return hit.org;
      const org = inner.bySlug(slug);
      cache.set(slug, { at: now(), org });
      org.catch(() => cache.delete(slug));
      return org;
    },
    withStatus: (statuses) => inner.withStatus(statuses),
    forget(slug) {
      if (slug) cache.delete(slug);
      else cache.clear();
    },
  };
}

/** The organization a subdomain serves: one that exists and is waiting for approval or active. */
export async function servedOrg(dir: Directory, slug: string): Promise<Org | null> {
  const org = await dir.bySlug(slug);
  return org && SERVED.includes(org.status) ? org : null;
}

const g = globalThis as unknown as { __wsDirectory?: ReturnType<typeof cachedDirectory> };

/** The process's directory, over the control plane (CONTROL_DATABASE_URL). */
export async function directory(): Promise<ReturnType<typeof cachedDirectory>> {
  if (!g.__wsDirectory) {
    const { controlDb } = await import("@/db/control/client");
    g.__wsDirectory ??= cachedDirectory(pgDirectory(controlDb()));
  }
  return g.__wsDirectory;
}
