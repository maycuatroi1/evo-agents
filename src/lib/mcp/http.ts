import { and, eq, inArray } from "drizzle-orm";
import { db, type Db } from "@/db/client";
import { assets, members } from "@/db/schema";
import { orgBaseUrl } from "../auth/keys";
import { loadBrain } from "../brain/store";
import { config, type Config } from "../config";
import { presignDownload } from "../dam/s3";
import { orgBucket } from "../dam/bucket";
import { inspectText } from "../dlp";
import { hubFetch } from "../hub";
import { kgClient } from "../kg/client";
import { mySpaces } from "../kg/context";
import { templatesOf } from "../pop/store";
import { activeRules } from "../rules/store";
import { currentSession } from "../session";
import type { Org } from "../tenant/context";
import { currentOrg } from "../tenant/request";
import type { OAuthDeps } from "./oauth";
import type { ServerDeps } from "./server";
import { connectionHubSession, dbStore, type McpConnection, type McpMember } from "./store";
import type { ToolBackend } from "./tools";

// The MCP server's handlers bound to the request's organization: its database, its subdomain as the issuer, its hub
// and its bucket.

export interface McpOrg {
  org: Org;
  cfg: Config;
  db: Db;
  issuer: string;
}

export async function mcpOrg(): Promise<McpOrg> {
  const org = await currentOrg();
  const cfg = config();
  return { org, cfg, db: db(), issuer: orgBaseUrl(org, cfg) };
}

export const oauthDeps = (o: McpOrg): OAuthDeps => ({ store: dbStore(o.db), issuer: o.issuer });

export const serverDeps = (o: McpOrg): ServerDeps => ({ store: dbStore(o.db), issuer: o.issuer, backend: (c, m) => dbBackend(o, c, m) });

/** The person signed in on the organization's subdomain, as the consent screen and its answer see them. */
export async function signedInMember(database: Db): Promise<McpMember | null> {
  const session = await currentSession();
  if (!session) return null;
  const [m] = await database
    .select({ id: members.id, login: members.hubLogin, name: members.displayName, status: members.status })
    .from(members)
    .where(eq(members.hubLogin, session.login));
  return m ?? null;
}

function dbBackend(o: McpOrg, connection: McpConnection, member: McpMember): ToolBackend {
  let hub: Promise<Awaited<ReturnType<typeof connectionHubSession>>> | null = null;
  const hubSession = () => (hub ??= connectionHubSession(o.db, o.org, connection.id, { hubUrl: o.cfg.hubUrl, sessionKey: o.cfg.sessionKey }));
  return {
    spaces: () => mySpaces(o.db, member.login),
    async graph(project) {
      const s = await hubSession();
      if (!s) return null;
      const call = (path: string, init: RequestInit) => hubFetch(o.cfg.hubUrl, s.token, path, init);
      const kg = kgClient({ hub: call, project, login: s.login });
      return { search: (q, limit) => kg.search(q, limit), inspect: (text) => inspectText(call, project, text) };
    },
    brain: (space) => loadBrain(o.db, space),
    rules: (spaceId) => activeRules(o.db, spaceId),
    async assets(spaceIds) {
      if (!spaceIds.length) return [];
      const rows = await o.db
        .select({
          id: assets.id,
          spaceId: assets.spaceId,
          name: assets.name,
          contentType: assets.contentType,
          objectKey: assets.objectKey,
          tags: assets.tags,
          licence: assets.licence,
          expiresAt: assets.rightsExpiresAt,
          channels: assets.channels,
          regions: assets.regions,
        })
        .from(assets)
        .where(and(inArray(assets.spaceId, spaceIds), eq(assets.status, "ready")))
        .limit(2000);
      return rows;
    },
    link: (key, seconds) => presignDownload(orgBucket(o.org), key, seconds),
    templates: (spaceId) => templatesOf(o.db, spaceId),
  };
}
