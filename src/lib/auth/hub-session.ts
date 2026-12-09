import { and, eq, isNull } from "drizzle-orm";
import type { Db } from "@/db/client";
import { hubSessions, members } from "@/db/schema";
import { exchangeAppSession, type AppSession } from "../hub";
import { openSecret, sealSecret } from "../tenant/keys";
import type { Org } from "../tenant/context";
import { orgSubkey } from "./keys";

// The hub session behind a sign-in. The app trades a member for their hub session with the organization's own hub app
// and secret, under the member's fixed hub subject: the hub keys a member by (app, subject), so every sign-in of the
// same person, by password or by SSO, reaches the same hub login <handle>_<app>. The token is sealed under the
// organization's key in hub_sessions, by the sign-in session it belongs to, and never leaves the server.

export interface HubDeps {
  hubUrl: string;
  sessionKey: string;
  fetch?: typeof fetch;
  now?: () => number;
}

export interface HubSession {
  token: string;
  login: string;
  expiresAt: string;
}

export type HubMember = Pick<typeof members.$inferSelect, "id" | "hubLogin" | "hubSubject" | "authUserId"> & { awaitsIdpSubject?: boolean };

/** The subject a member is known by on the hub: the one fixed on their row, else the one their first exchange will fix
 * (the SSO subject is fixed by the SSO sign-in before; a password-only member gets one of their account). A member
 * brought in by the legacy import has none until their first SSO sign-in: the hub already knows them by their IdP's
 * `sub`, and a subject of their account would be refused (409) on the login that `sub` holds. */
export function hubSubjectOf(member: Pick<HubMember, "hubSubject" | "authUserId" | "awaitsIdpSubject">): string | null {
  if (member.hubSubject) return member.hubSubject;
  if (member.awaitsIdpSubject) return null;
  return member.authUserId ? `cw:${member.authUserId}` : null;
}

/** The handle sent with the exchange: the member's login without the app's suffix. The hub keeps the login it gave at
 * the first exchange whatever handle comes after, so this only matters the first time. */
export function hubHandleOf(hubLogin: string, app: string): string {
  const suffix = `_${app}`;
  const base = hubLogin.endsWith(suffix) ? hubLogin.slice(0, -suffix.length) : hubLogin;
  return base.replace(/[^A-Za-z0-9-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60) || "member";
}

const purpose = (authSessionId: string) => `hub-session:${authSessionId}`;
const SKEW_MS = 60_000;

/** The hub session of a sign-in session: the stored one while it lasts, else a new exchange. Null when the organization
 * has no hub app secret yet (it awaits the platform's approval), the member has no subject, or the hub refuses. */
export async function hubSessionFor(db: Db, org: Org, authSessionId: string, member: HubMember, deps: HubDeps): Promise<HubSession | null> {
  const now = deps.now?.() ?? Date.now();
  const key = orgSubkey(org, deps.sessionKey, "hub-session");
  const [held] = await db.select().from(hubSessions).where(eq(hubSessions.authSessionId, authSessionId));
  if (held && held.expiresAt.getTime() - SKEW_MS > now) {
    try {
      return { token: openSecret(key, purpose(authSessionId), held.sealed), login: held.login, expiresAt: held.expiresAt.toISOString() };
    } catch {
      // A box of another key (the organization's key was rotated): exchange again.
    }
  }
  const hub = await exchangeHubSession(db, org, member, deps);
  if (!hub) return null;
  const expiresAt = new Date(hub.expiresAt);
  const sealed = sealSecret(key, purpose(authSessionId), hub.token);
  await db
    .insert(hubSessions)
    .values({ authSessionId, sealed, login: hub.login, expiresAt })
    .onConflictDoUpdate({ target: hubSessions.authSessionId, set: { sealed, login: hub.login, expiresAt } });
  return hub;
}

/** A new hub session for the member, stored nowhere: the caller keeps it (a sign-in session above, an MCP connection
 * in src/lib/mcp/store.ts). Null as hubSessionFor says. */
export async function exchangeHubSession(db: Db, org: Org, member: HubMember, deps: HubDeps): Promise<HubSession | null> {
  if (!org.hubAppSecret) return null;
  const subject = hubSubjectOf(member);
  if (!subject) return null;
  let hub: AppSession;
  try {
    hub = await exchangeAppSession(
      { hubUrl: deps.hubUrl, appName: org.hubApp, appSecret: org.hubAppSecret, fetch: deps.fetch, now: deps.now },
      { subject, login: hubHandleOf(member.hubLogin, org.hubApp) },
    );
  } catch {
    return null;
  }
  await fixIdentity(db, member, subject, hub.login);
  return { token: hub.token, login: hub.login, expiresAt: new Date(hub.expires_at).toISOString() };
}

/** Fix the member's subject at their first exchange, and follow the login the hub gave. */
async function fixIdentity(db: Db, member: HubMember, subject: string, login: string): Promise<void> {
  if (!member.hubSubject) {
    await db.update(members).set({ hubSubject: subject }).where(and(eq(members.id, member.id), isNull(members.hubSubject)));
    member.hubSubject = subject;
  }
  if (login !== member.hubLogin) {
    try {
      await db.update(members).set({ hubLogin: login }).where(eq(members.id, member.id));
      member.hubLogin = login;
    } catch {
      // Another row holds that login (a person removed and back): keep the row as it is; the admin resolves it.
    }
  }
}

/** Drop a sign-in session's hub session from the store (on sign-out). */
export async function forgetHubSession(db: Db, authSessionId: string): Promise<void> {
  await db.delete(hubSessions).where(eq(hubSessions.authSessionId, authSessionId));
}
