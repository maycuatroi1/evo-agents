import { createHash, randomBytes, randomUUID } from "node:crypto";
import { and, eq, gte, inArray, sql } from "drizzle-orm";
import type { Db } from "@/db/client";
import { connectorCalls, connectorJobs, connectorKeys, connectorRoutes, connectorSettings, connectorSpaces } from "@/db/schema";
import { blankGovernance, type Governance } from "./governance";
import { DATA_LEVELS, defaultRoute, type DataLevel, type Region, type Route } from "./registry";
import type { ConnectorStore, KeySource } from "./service";
import { platformKeySource, type PlatformKeySource } from "../platform/provider-keys";
import { currentVault, VaultError, type Vault } from "./vault";
import { orgHost } from "../tenant/host";
import { currentOrgSlug } from "../tenant/request";
import { rootDomainOf } from "../config";

// The connectors' tables on Postgres, as the service reads them. The key's box is selected only by `credentials`,
// which opens it for one call; nothing here returns it to a page.

export const monthStart = sql`date_trunc('month', now() at time zone 'utc') at time zone 'utc'`;
/** A job not ended yet. */
export const OPEN = inArray(connectorJobs.status, ["queued", "running"]);
const SPENDING = ["ok", "pending"];

export function governanceOf(row: typeof connectorSettings.$inferSelect | undefined, connector: string): Governance {
  if (!row) return blankGovernance(connector);
  return {
    connector,
    region: (row.region as Region | null) ?? null,
    retainsPrompts: row.retainsPrompts,
    trainsOnData: row.trainsOnData,
    ipIndemnity: row.ipIndemnity,
    itApproval: row.itApproval ?? null,
    legalApproval: row.legalApproval ?? null,
    regionApproval: row.regionApproval ?? null,
    reviewBy: row.reviewBy,
    monthlyCapUsd: row.monthlyCapUsd,
    disabled: row.disabled,
  };
}

export function routeOf(row: typeof connectorRoutes.$inferSelect | undefined, slot: string): Route {
  if (!row) return defaultRoute(slot);
  const level = (DATA_LEVELS as readonly string[]).includes(row.maxLevel) ? (row.maxLevel as DataLevel) : "internal";
  return { slot, primary: row.primary ?? null, fallback: row.fallback ?? null, maxLevel: level, monthlyCapUsd: row.monthlyCapUsd };
}

/** The https origin providers call back on (CONNECTOR_WEBHOOK_BASE); none, and long jobs are polled only. For an
 * organization, the callback goes to its own subdomain under WORKSPACE_ROOT_DOMAIN, where its job is. */
export function webhookBase(env: Record<string, string | undefined> = process.env, org: string | null = null): string | null {
  const raw = env.CONNECTOR_WEBHOOK_BASE;
  if (!raw) return null;
  try {
    const u = new URL(raw);
    if (u.protocol !== "https:") return null;
    if (org && env.WORKSPACE_ROOT_DOMAIN) return `https://${orgHost(org, rootDomainOf(env.WORKSPACE_ROOT_DOMAIN))}`;
    return u.origin;
  } catch {
    return null;
  }
}

export const tokenHash = (token: string) => createHash("sha256").update(token).digest("hex");

/** What the organization's calls with the platform's keys spent this month. */
export async function platformSpent(db: Db): Promise<number> {
  const [row] = await db
    .select({ usd: sql<number>`coalesce(sum(${connectorCalls.costUsd}), 0)::float8` })
    .from(connectorCalls)
    .where(and(eq(connectorCalls.source, "platform"), inArray(connectorCalls.status, SPENDING), gte(connectorCalls.createdAt, monthStart)));
  return Number(row?.usd ?? 0);
}

/** The connectors' store in `db`; their keys open with `vault`, else the vault of the organization the code runs for,
 * and a connector without a key of its own calls with the platform's key from `platform`. */
export function pgConnectorStore(db: Db, vault?: Vault, platform: PlatformKeySource = platformKeySource()): ConnectorStore {
  const hasKey = async (connector: string) => {
    const [row] = await db.select({ c: connectorKeys.connector }).from(connectorKeys).where(eq(connectorKeys.connector, connector));
    return !!row;
  };
  return {
    async governance(connector) {
      const [row] = await db.select().from(connectorSettings).where(eq(connectorSettings.connector, connector));
      return governanceOf(row, connector);
    },
    hasKey,
    async platformKey(connector) {
      const settings = await platform.settings();
      if (!settings?.on || (await hasKey(connector))) return null;
      const grant = await platform.key(connector);
      return grant ? { approval: grant.approval, capUsd: settings.capUsd, spentUsd: await platformSpent(db) } : null;
    },
    async credentials(connector, source: KeySource = "org") {
      if (source === "platform") {
        const settings = await platform.settings();
        return settings?.on ? ((await platform.key(connector))?.fields ?? null) : null;
      }
      const [row] = await db.select({ box: connectorKeys.box, masterId: connectorKeys.masterId }).from(connectorKeys).where(eq(connectorKeys.connector, connector));
      if (!row) return null;
      try {
        return (vault ?? (await currentVault())).open(connector, row);
      } catch (e) {
        if (e instanceof VaultError) return null;
        throw e;
      }
    },
    async spaceEnabled(connector, spaceId, unset = false) {
      const [row] = await db
        .select({ enabled: connectorSpaces.enabled })
        .from(connectorSpaces)
        .where(and(eq(connectorSpaces.connector, connector), eq(connectorSpaces.spaceId, spaceId)));
      return row?.enabled ?? unset;
    },
    async route(slot) {
      const [row] = await db.select().from(connectorRoutes).where(eq(connectorRoutes.slot, slot));
      return routeOf(row, slot);
    },
    async connectorSpent(connector) {
      const [row] = await db
        .select({ usd: sql<number>`coalesce(sum(${connectorCalls.costUsd}), 0)::float8` })
        .from(connectorCalls)
        .where(and(eq(connectorCalls.connector, connector), inArray(connectorCalls.status, SPENDING), gte(connectorCalls.createdAt, monthStart)));
      return Number(row?.usd ?? 0);
    },
    async slotSpent(slot) {
      const [row] = await db
        .select({ usd: sql<number>`coalesce(sum(${connectorCalls.costUsd}), 0)::float8` })
        .from(connectorCalls)
        .where(and(eq(connectorCalls.slot, slot), inArray(connectorCalls.status, SPENDING), gte(connectorCalls.createdAt, monthStart)));
      return Number(row?.usd ?? 0);
    },
    async record(call) {
      const [row] = await db.insert(connectorCalls).values(call).returning({ id: connectorCalls.id });
      return row!.id;
    },
    async enqueue(job, webhook) {
      const id = randomUUID();
      const base = webhook ? webhookBase(process.env, await currentOrgSlug()) : null;
      const token = base ? randomBytes(24).toString("base64url") : null;
      const { webhookUrl: _drop, ...request } = job.request;
      void _drop;
      await db.insert(connectorJobs).values({
        id,
        callId: job.callId,
        connector: job.connector,
        model: job.model,
        request: {
          ...request,
          slot: job.slot,
          level: job.level,
          login: job.login,
          dlp: { mode: job.inspection.mode, findings: job.inspection.findings },
          ...(job.provenance ? { provenance: job.provenance } : {}),
          ...(job.source === "platform" ? { source: job.source } : {}),
        },
        handle: job.handle || null,
        status: "queued",
        progress: job.progress,
        webhookTokenHash: token ? tokenHash(token) : null,
        spaceId: job.spaceId,
        campaignId: job.campaignId,
        createdBy: job.memberId,
        // The first poll waits for the provider to start.
        nextPollAt: sql`now() + interval '5 seconds'`,
      });
      return { jobId: id, webhookUrl: base && token ? `${base}/api/webhooks/connectors/${id}?token=${token}` : null };
    },
    async started(jobId, handle, progress) {
      await db
        .update(connectorJobs)
        .set({ handle, progress, status: "running", updatedAt: sql`now()` })
        .where(and(eq(connectorJobs.id, jobId), eq(connectorJobs.status, "queued")));
    },
    async settle(callId, jobId, end, lease) {
      return db.transaction(async (tx) => {
        // The job first: a job already ended, or claimed since by another worker, keeps its end and its call.
        const ended = await tx
          .update(connectorJobs)
          .set({ status: end.status === "ok" ? "done" : "failed", error: end.status === "ok" ? null : end.message, progress: end.status === "ok" ? 1 : null, leaseUntil: null, leaseToken: null, updatedAt: sql`now()` })
          .where(and(eq(connectorJobs.id, jobId), OPEN, lease ? eq(connectorJobs.leaseToken, lease) : undefined))
          .returning({ id: connectorJobs.id });
        if (!ended.length) return false;
        await tx
          .update(connectorCalls)
          .set({ status: end.status, costUsd: end.costUsd, durationMs: end.durationMs, reason: end.reason, message: end.message, ...(end.assetIds ? { assetIds: end.assetIds } : {}) })
          .where(eq(connectorCalls.id, callId));
        return true;
      });
    },
  };
}
