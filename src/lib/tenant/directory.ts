import { eq, inArray } from "drizzle-orm";
import type { ControlDb } from "@/db/control/client";
import { orgs } from "@/db/control/schema";
import type { Org } from "./context";
import { SERVED, type OrgStatus } from "./host";
import { masterKeysFrom, openOptional, unwrapDataKey, type MasterKeys } from "./keys";

// The control plane's directory of organizations, as the app reads it: by slug for a request, by status for the
// workers and the scripts that go over every organization. An organization's secrets are opened here, under its data key
// unwrapped with the platform's master key, and live only in the process's memory from then on.

export interface Directory {
  bySlug(slug: string): Promise<Org | null>;
  withStatus(statuses: readonly OrgStatus[]): Promise<Org[]>;
}

const columns = {
  id: orgs.id,
  slug: orgs.slug,
  name: orgs.name,
  status: orgs.status,
  bucket: orgs.bucket,
  hubApp: orgs.hubApp,
  hubProject: orgs.hubProject,
  dataKey: orgs.dataKey,
  sealedDatabaseUrl: orgs.sealedDatabaseUrl,
  bucketAccessKey: orgs.bucketAccessKey,
  sealedBucketSecretKey: orgs.sealedBucketSecretKey,
  sealedHubAppSecret: orgs.sealedHubAppSecret,
  sealedWebhookSecret: orgs.sealedWebhookSecret,
  platformKeysOn: orgs.platformKeysOn,
  platformCapUsd: orgs.platformCapUsd,
};

/** The purposes an organization's secrets in the control plane are sealed for (the additional data of each box). */
export const SECRET = {
  databaseUrl: "database-url",
  bucketSecretKey: "bucket-secret-key",
  hubAppSecret: "hub-app-secret",
  webhookSecret: "webhook-secret",
} as const;

type Row = { [K in keyof typeof columns]: (typeof orgs.$inferSelect)[K] };

/** An organization's record with its secrets opened. One without a data key yet has none to open. */
export function openOrg(row: Row, master: MasterKeys): Org {
  const base = {
    id: row.id,
    slug: row.slug,
    name: row.name,
    status: row.status,
    bucket: row.bucket,
    hubApp: row.hubApp,
    hubProject: row.hubProject,
    platformKeys: { on: row.platformKeysOn, capUsd: row.platformCapUsd },
  };
  if (!row.dataKey) return { ...base, databaseUrl: "", bucketKey: null, dataKey: null, hubAppSecret: null, webhookSecret: null };
  const key = unwrapDataKey(master, row.id, row.dataKey);
  const secretKey = openOptional(key, SECRET.bucketSecretKey, row.sealedBucketSecretKey);
  return {
    ...base,
    databaseUrl: openOptional(key, SECRET.databaseUrl, row.sealedDatabaseUrl) ?? "",
    bucketKey: row.bucketAccessKey && secretKey ? { accessKeyId: row.bucketAccessKey, secretAccessKey: secretKey } : null,
    dataKey: key,
    hubAppSecret: openOptional(key, SECRET.hubAppSecret, row.sealedHubAppSecret),
    webhookSecret: openOptional(key, SECRET.webhookSecret, row.sealedWebhookSecret),
  };
}

export function pgDirectory(d: ControlDb, master: MasterKeys = masterKeysFrom()): Directory {
  return {
    async bySlug(slug) {
      const [row] = await d.select(columns).from(orgs).where(eq(orgs.slug, slug));
      return row ? openOrg(row, master) : null;
    },
    async withStatus(statuses) {
      const rows = await d.select(columns).from(orgs).where(inArray(orgs.status, [...statuses])).orderBy(orgs.slug);
      return rows.map((r) => openOrg(r, master));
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
