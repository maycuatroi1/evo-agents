import { gte, inArray, sql } from "drizzle-orm";
import { NextResponse } from "next/server";
import type { Db } from "@/db/client";
import { connectorCalls, connectorKeys, connectorRoutes, connectorSettings, connectorSpaces, spaces } from "@/db/schema";
import { SAFE_METHODS, sameOrigin } from "../same-origin";
import { currentSession, type Session } from "../session";
import { statusOf, withPlatformApproval, type ConnectorStatus, type Governance } from "./governance";
import type { HubLanguage, HubModels } from "./hub-models";
import { CONNECTORS, type Capability } from "./registry";
import { routesWith } from "./routing";
import { governanceOf, monthStart, platformSpent, routeOf } from "./store";
import { platformKeySource, type PlatformKeySource, type ProviderGrant } from "../platform/provider-keys";
import { currentVault } from "./vault";

// What the Connectors screen reads: every connector with its governance, its status, its key's dates (never the
// key), the brand spaces it is on for, this month's spend and its recent calls with their DLP result; the Routing
// table; and the month's usage by connector. Admins of the hub only.

export type AdminGuard = { ok: true; session: Session } | { ok: false; response: NextResponse };

/** Signed in, an admin of the hub, and same-origin on a write. */
export async function guardAdmin(req: Request): Promise<AdminGuard> {
  const session = await currentSession();
  if (!session) return { ok: false, response: NextResponse.json({ error: "not signed in" }, { status: 401 }) };
  if (!session.admin) return { ok: false, response: NextResponse.json({ error: "admins only" }, { status: 403 }) };
  if (!SAFE_METHODS.has(req.method) && !sameOrigin(req)) {
    return { ok: false, response: NextResponse.json({ error: "cross-origin write refused" }, { status: 403 }) };
  }
  return { ok: true, session };
}

export interface RecentCall {
  id: string;
  at: string;
  slot: string | null;
  model: string;
  status: string;
  excerpt: string | null;
  dlpMode: string | null;
  masked: number;
  blocked: boolean;
  reason: string | null;
  message: string | null;
  fallbackFrom: string | null;
  costUsd: number;
}

export interface ConnectorView {
  id: string;
  capability: Capability;
  status: ConnectorStatus;
  governance: Governance;
  /** `platform`: the connector has no key of its own and calls with the platform's. */
  key: { present: boolean; addedBy: string | null; addedAt: string | null; rotatedAt: string | null; stale: boolean; platform: boolean };
  spaces: { slug: string; name: string; enabled: boolean }[];
  spentUsd: number;
  calls: number;
  recent: RecentCall[];
  hub: HubLanguage | null;
}

export interface UsageRow {
  connector: string;
  spentUsd: number;
  calls: number;
  masked: number;
  blocked: number;
}

export interface Overview {
  vaultReady: boolean;
  gateway: HubModels["gateway"];
  connectors: ConnectorView[];
  routes: ReturnType<typeof routesWith>;
  usage: UsageRow[];
  month: string;
  /** The platform's keys for the organization: on or off, the month's cap and what they spent; null without any. */
  platformKeys: { on: boolean; capUsd: number; spentUsd: number } | null;
}

const iso = (d: Date | null | undefined) => (d ? d.toISOString() : null);

export async function overview(db: Db, hub: HubModels | null, now = new Date(), platform: PlatformKeySource = platformKeySource()): Promise<Overview> {
  const vault = await currentVault();
  const platformSettings = await platform.settings();
  const grants = new Map<string, ProviderGrant>();
  if (platformSettings?.on) {
    for (const c of CONNECTORS) {
      const grant = c.route === "adapter" ? await platform.key(c.id) : null;
      if (grant) grants.set(c.id, grant);
    }
  }
  const [settings, keys, spaceRows, enabled, routeRows, usage, recent] = await Promise.all([
    db.select().from(connectorSettings),
    db
      .select({ connector: connectorKeys.connector, masterId: connectorKeys.masterId, addedBy: connectorKeys.addedBy, addedAt: connectorKeys.addedAt, rotatedAt: connectorKeys.rotatedAt })
      .from(connectorKeys),
    db.select({ id: spaces.id, slug: spaces.slug, name: spaces.name }).from(spaces).orderBy(spaces.name),
    db.select().from(connectorSpaces),
    db.select().from(connectorRoutes),
    db
      .select({
        connector: connectorCalls.connector,
        spentUsd: sql<number>`coalesce(sum(${connectorCalls.costUsd}) filter (where ${connectorCalls.status} in ('ok', 'pending')), 0)::float8`,
        calls: sql<number>`count(*)::int`,
        masked: sql<number>`count(*) filter (where jsonb_array_length(${connectorCalls.dlpFindings}) > 0 and ${connectorCalls.status} <> 'blocked')::int`,
        blocked: sql<number>`count(*) filter (where ${connectorCalls.status} = 'blocked')::int`,
      })
      .from(connectorCalls)
      .where(gte(connectorCalls.createdAt, monthStart))
      .groupBy(connectorCalls.connector),
    // The last calls of each connector: a window over the month's calls.
    db.execute(sql`
      select * from (
        select id, connector, slot, model, status, excerpt, dlp_mode, dlp_findings, reason, message, fallback_from, cost_usd, created_at,
               row_number() over (partition by connector order by created_at desc) as n
        from connector_calls where created_at >= now() - interval '31 days'
      ) c where n <= 8 order by created_at desc`),
  ]);
  const recentRows = recent.rows as {
    id: string;
    connector: string;
    slot: string | null;
    model: string;
    status: string;
    excerpt: string | null;
    dlp_mode: string | null;
    dlp_findings: { kind: string; count: number }[];
    reason: string | null;
    message: string | null;
    fallback_from: string | null;
    cost_usd: number;
    created_at: string | Date;
  }[];
  const views: ConnectorView[] = CONNECTORS.map((c) => {
    const key = keys.find((k) => k.connector === c.id);
    const grant = key ? null : (grants.get(c.id) ?? null);
    const own = governanceOf(settings.find((s) => s.connector === c.id), c.id);
    const governance = grant ? withPlatformApproval(own, grant.approval) : own;
    const lang = c.route === "hub" ? (hub?.languages.find((l) => l.connector === c.id) ?? null) : null;
    // A language model is ready when the hub has an account that runs it; an adapter when its key is sealed here.
    const ready = c.route === "hub" ? !!lang && lang.models.length > 0 : !!key || !!grant;
    const u = usage.find((x) => x.connector === c.id);
    return {
      id: c.id,
      capability: c.capability,
      status: statusOf(c, governance, ready, now),
      governance,
      key: { present: !!key, addedBy: key?.addedBy ?? null, addedAt: iso(key?.addedAt), rotatedAt: iso(key?.rotatedAt), stale: key ? vault.stale({ box: "", masterId: key.masterId }) : false, platform: !!grant },
      spaces: spaceRows.map((s) => {
        const row = enabled.find((e) => e.connector === c.id && e.spaceId === s.id);
        return { slug: s.slug, name: s.name, enabled: row ? row.enabled : !!grant };
      }),
      spentUsd: Number(u?.spentUsd ?? 0),
      calls: Number(u?.calls ?? 0),
      recent: recentRows
        .filter((r) => r.connector === c.id)
        .map((r) => ({
          id: r.id,
          at: new Date(r.created_at).toISOString(),
          slot: r.slot,
          model: r.model,
          status: r.status,
          excerpt: r.excerpt,
          dlpMode: r.dlp_mode,
          masked: (r.dlp_findings ?? []).reduce((n, f) => n + (f.count ?? 0), 0),
          blocked: r.status === "blocked",
          reason: r.reason,
          message: r.message,
          fallbackFrom: r.fallback_from,
          costUsd: Number(r.cost_usd ?? 0),
        })),
      hub: lang,
    };
  });
  return {
    vaultReady: vault.ready,
    gateway: hub?.gateway ?? "unknown",
    connectors: views,
    routes: routesWith(routeRows.map((r) => routeOf(r, r.slot))),
    usage: usage.map((u) => ({ connector: u.connector, spentUsd: Number(u.spentUsd), calls: Number(u.calls), masked: Number(u.masked), blocked: Number(u.blocked) })),
    month: now.toISOString().slice(0, 7),
    platformKeys: platformSettings ? { ...platformSettings, spentUsd: await platformSpent(db) } : null,
  };
}

/** The spaces by slug, for a write that names them. */
export async function spaceIdsOf(db: Db, slugs: string[]): Promise<Map<string, string>> {
  if (!slugs.length) return new Map();
  const rows = await db.select({ id: spaces.id, slug: spaces.slug }).from(spaces).where(inArray(spaces.slug, slugs));
  return new Map(rows.map((r) => [r.slug, r.id]));
}

