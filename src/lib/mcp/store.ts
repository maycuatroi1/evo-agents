import { and, desc, eq, isNull, lt } from "drizzle-orm";
import type { Db } from "@/db/client";
import { mcpClients, mcpCodes, mcpConnections, mcpSettings, members } from "@/db/schema";
import { audit, type AuditEntry } from "../access/store";
import type { MemberStatus } from "../access/model";
import { exchangeHubSession, type HubDeps, type HubSession } from "../auth/hub-session";
import { orgSubkey } from "../auth/keys";
import { openSecret, sealSecret } from "../tenant/keys";
import type { Org } from "../tenant/context";
import { readSettings, type McpSettings } from "./model";

// Where the MCP server keeps its OAuth records, in the organization's own database: the clients assistants registered,
// the codes in flight, each person's connections with their token hashes, and the admin's settings. A token is found
// by its hash only; whether it still opens anything (expired, revoked, its person deactivated) is the server's call at
// each request, so a revocation holds from the next call on.

export interface McpMember {
  id: string;
  login: string;
  name: string;
  status: MemberStatus;
}

export interface McpClient {
  clientId: string;
  name: string;
  redirectUris: string[];
}

export interface McpCode {
  codeHash: string;
  clientId: string;
  memberId: string;
  redirectUri: string;
  codeChallenge: string;
  resource: string;
  expiresAt: Date;
}

export interface McpConnection {
  id: string;
  clientId: string;
  clientName: string;
  memberId: string;
  resource: string;
  accessExpiresAt: Date;
  refreshExpiresAt: Date;
  revokedAt: Date | null;
}

export interface TokenPair {
  accessHash: string;
  accessExpiresAt: Date;
  refreshHash: string;
  refreshExpiresAt: Date;
}

export interface McpStore {
  settings(): Promise<McpSettings>;
  member(id: string): Promise<McpMember | null>;
  addClient(c: McpClient): Promise<void>;
  client(clientId: string): Promise<McpClient | null>;
  addCode(c: McpCode): Promise<void>;
  /** The code, removed in the same step: a second exchange of it finds nothing. */
  takeCode(codeHash: string): Promise<McpCode | null>;
  addConnection(c: { clientId: string; memberId: string; resource: string } & TokenPair): Promise<string>;
  connectionByAccess(accessHash: string): Promise<McpConnection | null>;
  connectionByRefresh(refreshHash: string): Promise<McpConnection | null>;
  /** New tokens for a live connection, only while `refreshHash` is still its refresh token: false otherwise. */
  rotate(id: string, refreshHash: string, next: TokenPair): Promise<boolean>;
  revoke(id: string, by: string, at: Date): Promise<void>;
  touch(id: string, at: Date): Promise<void>;
  audit(e: AuditEntry): Promise<void>;
}

const connectionColumns = {
  id: mcpConnections.id,
  clientId: mcpConnections.clientId,
  clientName: mcpClients.name,
  memberId: mcpConnections.memberId,
  resource: mcpConnections.resource,
  accessExpiresAt: mcpConnections.accessExpiresAt,
  refreshExpiresAt: mcpConnections.refreshExpiresAt,
  revokedAt: mcpConnections.revokedAt,
};

export function dbStore(db: Db): McpStore {
  const connectionWhere = async (where: ReturnType<typeof eq>) => {
    const [c] = await db.select(connectionColumns).from(mcpConnections).innerJoin(mcpClients, eq(mcpClients.clientId, mcpConnections.clientId)).where(where);
    return c ?? null;
  };
  return {
    settings: () => loadSettings(db),
    async member(id) {
      const [m] = await db.select({ id: members.id, login: members.hubLogin, name: members.displayName, status: members.status }).from(members).where(eq(members.id, id));
      return m ?? null;
    },
    async addClient(c) {
      await db.insert(mcpClients).values(c);
    },
    async client(clientId) {
      const [c] = await db.select({ clientId: mcpClients.clientId, name: mcpClients.name, redirectUris: mcpClients.redirectUris }).from(mcpClients).where(eq(mcpClients.clientId, clientId));
      return c ?? null;
    },
    async addCode(c) {
      await db.delete(mcpCodes).where(lt(mcpCodes.expiresAt, new Date()));
      await db.insert(mcpCodes).values(c);
    },
    async takeCode(codeHash) {
      const [c] = await db.delete(mcpCodes).where(eq(mcpCodes.codeHash, codeHash)).returning();
      return c ?? null;
    },
    async addConnection(c) {
      const [row] = await db.insert(mcpConnections).values(c).returning({ id: mcpConnections.id });
      return row!.id;
    },
    connectionByAccess: (h) => connectionWhere(eq(mcpConnections.accessHash, h)),
    connectionByRefresh: (h) => connectionWhere(eq(mcpConnections.refreshHash, h)),
    async rotate(id, refreshHash, next) {
      const done = await db
        .update(mcpConnections)
        .set(next)
        .where(and(eq(mcpConnections.id, id), eq(mcpConnections.refreshHash, refreshHash), isNull(mcpConnections.revokedAt)))
        .returning({ id: mcpConnections.id });
      return done.length === 1;
    },
    async revoke(id, by, at) {
      await db.update(mcpConnections).set({ revokedAt: at, revokedBy: by, hubSealed: null }).where(and(eq(mcpConnections.id, id), isNull(mcpConnections.revokedAt)));
    },
    async touch(id, at) {
      await db.update(mcpConnections).set({ lastUsedAt: at }).where(eq(mcpConnections.id, id));
    },
    audit: (e) => audit(db, e),
  };
}

export async function loadSettings(db: Db): Promise<McpSettings> {
  const [row] = await db.select().from(mcpSettings).where(eq(mcpSettings.id, 1));
  return readSettings(row);
}

export async function saveSettings(db: Db, by: { login: string; name: string }, s: McpSettings): Promise<void> {
  const clean = readSettings(s);
  await db.transaction(async (tx) => {
    const values = { tools: clean.tools, maxLevel: clean.maxLevel, updatedBy: by.login, updatedAt: new Date() };
    await tx.insert(mcpSettings).values({ id: 1, ...values }).onConflictDoUpdate({ target: mcpSettings.id, set: values });
    await audit(tx, {
      actor: by,
      category: "mcp",
      action: "mcp.settings",
      target: `${clean.tools.length ? clean.tools.join(", ") : "no tools"}, at most ${clean.maxLevel}`,
      result: "ok",
      detail: { ...clean },
    });
  });
}

export interface ConnectionView {
  id: string;
  client: string;
  login: string;
  name: string;
  createdAt: string;
  lastUsedAt: string | null;
  revokedAt: string | null;
  revokedBy: string | null;
}

/** Every connection, the live ones first, then the newest. */
export async function listConnections(db: Db): Promise<ConnectionView[]> {
  const rows = await db
    .select({
      id: mcpConnections.id,
      client: mcpClients.name,
      login: members.hubLogin,
      name: members.displayName,
      createdAt: mcpConnections.createdAt,
      lastUsedAt: mcpConnections.lastUsedAt,
      revokedAt: mcpConnections.revokedAt,
      revokedBy: mcpConnections.revokedBy,
    })
    .from(mcpConnections)
    .innerJoin(mcpClients, eq(mcpClients.clientId, mcpConnections.clientId))
    .innerJoin(members, eq(members.id, mcpConnections.memberId))
    .orderBy(desc(mcpConnections.createdAt))
    .limit(500);
  const iso = (d: Date | null) => (d ? d.toISOString() : null);
  return rows
    .map((r) => ({ ...r, createdAt: r.createdAt.toISOString(), lastUsedAt: iso(r.lastUsedAt), revokedAt: iso(r.revokedAt) }))
    .sort((a, b) => Number(a.revokedAt !== null) - Number(b.revokedAt !== null));
}

/** Revoke one connection; false when there is no live one by that id. */
export async function revokeConnection(db: Db, by: { login: string; name: string }, id: string): Promise<boolean> {
  return db.transaction(async (tx) => {
    const gone = await tx
      .update(mcpConnections)
      .set({ revokedAt: new Date(), revokedBy: by.login, hubSealed: null })
      .where(and(eq(mcpConnections.id, id), isNull(mcpConnections.revokedAt)))
      .returning({ client: mcpConnections.clientId, member: mcpConnections.memberId });
    if (!gone.length) return false;
    await audit(tx, { actor: by, category: "mcp", action: "mcp.revoke", target: `connection ${id}`, result: "ok", detail: { connection: id, client: gone[0]!.client } });
    return true;
  });
}

/** Revoke every live connection of a person; how many there were, or null when the login is nobody's. */
export async function revokeMember(db: Db, by: { login: string; name: string }, login: string): Promise<number | null> {
  return db.transaction(async (tx) => {
    const [m] = await tx.select({ id: members.id, name: members.displayName }).from(members).where(eq(members.hubLogin, login));
    if (!m) return null;
    const gone = await tx
      .update(mcpConnections)
      .set({ revokedAt: new Date(), revokedBy: by.login, hubSealed: null })
      .where(and(eq(mcpConnections.memberId, m.id), isNull(mcpConnections.revokedAt)))
      .returning({ id: mcpConnections.id });
    await audit(tx, { actor: by, category: "mcp", action: "mcp.revoke_all", target: `${m.name}: ${gone.length} connection(s)`, result: "ok", detail: { login, connections: gone.map((g) => g.id) } });
    return gone.length;
  });
}

const SKEW_MS = 60_000;
const hubPurpose = (id: string) => `mcp-hub-session:${id}`;

/** The hub session a connection reads the graph with: the one kept on it while it lasts, else a new exchange for its
 * person. Null when the organization or the person has none to give. */
export async function connectionHubSession(db: Db, org: Org, connectionId: string, deps: HubDeps): Promise<HubSession | null> {
  const now = deps.now?.() ?? Date.now();
  const key = orgSubkey(org, deps.sessionKey, "mcp-hub-session");
  const [row] = await db
    .select({ sealed: mcpConnections.hubSealed, login: mcpConnections.hubLogin, expiresAt: mcpConnections.hubExpiresAt, revokedAt: mcpConnections.revokedAt, member: members })
    .from(mcpConnections)
    .innerJoin(members, eq(members.id, mcpConnections.memberId))
    .where(eq(mcpConnections.id, connectionId));
  if (!row || row.revokedAt || row.member.status !== "active") return null;
  if (row.sealed && row.login && row.expiresAt && row.expiresAt.getTime() - SKEW_MS > now) {
    try {
      return { token: openSecret(key, hubPurpose(connectionId), row.sealed), login: row.login, expiresAt: row.expiresAt.toISOString() };
    } catch {
      // Sealed under a key since rotated: exchange again.
    }
  }
  const hub = await exchangeHubSession(db, org, row.member, deps);
  if (!hub) return null;
  await db
    .update(mcpConnections)
    .set({ hubSealed: sealSecret(key, hubPurpose(connectionId), hub.token), hubLogin: hub.login, hubExpiresAt: new Date(hub.expiresAt) })
    .where(and(eq(mcpConnections.id, connectionId), isNull(mcpConnections.revokedAt)));
  return hub;
}
