import { eq } from "drizzle-orm";
import type { Db } from "@/db/client";
import { authPolicy, members } from "@/db/schema";
import { audit, type Actor } from "../access/store";
import type { Org } from "../tenant/context";
import { hasPassword } from "./accounts";
import { hubSessionFor, type HubDeps } from "./hub-session";
import { ssoRequired } from "./sso-connections";

// From a sign-in session to the app's Session: the member it belongs to, their role in the organization, and their hub
// session. The hub's own admin flag plays no part: an organization's admins are the members its database names admin.

export interface Session {
  /** The organization the session was made on: it is good on that organization's host only. */
  org: string;
  /** The hub session's token, server-side only; empty when the organization has no hub app yet or the hub refused. */
  token: string;
  login: string;
  name?: string;
  /** An admin of this organization: the member's workspace role, never the hub's admin flag. */
  admin: boolean;
  expiresAt: string;
}

export type Resolved =
  | { kind: "ok"; session: Session }
  /** Signed in, but the organization requires MFA and this member has not set it up: only the security page is open. */
  | { kind: "mfa-setup"; org: string; login: string; name: string };

export interface SignInSession {
  session: { id: string; expiresAt: Date | string };
  user: { id: string; twoFactorEnabled?: boolean | null };
}

/** Whether the organization requires every password member to use TOTP. */
export async function mfaRequired(db: Db): Promise<boolean> {
  const [row] = await db.select({ on: authPolicy.mfaRequired }).from(authPolicy).where(eq(authPolicy.id, 1));
  return row?.on ?? false;
}

export async function setMfaRequired(db: Db, by: Pick<Actor, "login" | "name">, on: boolean): Promise<void> {
  await db.transaction(async (tx) => {
    await tx
      .insert(authPolicy)
      .values({ id: 1, mfaRequired: on, updatedBy: by.login, updatedAt: new Date() })
      .onConflictDoUpdate({ target: authPolicy.id, set: { mfaRequired: on, updatedBy: by.login, updatedAt: new Date() } });
    await audit(tx, { actor: by, category: "access", action: "policy.mfa", target: on ? "MFA required" : "MFA optional", result: "ok" });
  });
}

/** The app's session for a sign-in session, or null: no member for the account, or a deactivated one. */
export async function resolveSignIn(db: Db, org: Org, signedIn: SignInSession, deps: HubDeps): Promise<Resolved | null> {
  const [member] = await db.select().from(members).where(eq(members.authUserId, signedIn.user.id));
  if (!member || member.status !== "active") return null;
  // TOTP for every password member when the organization requires MFA, and for the admins who keep a password when it
  // requires SSO.
  const needsMfa = (await mfaRequired(db)) || (member.workspaceRole === "admin" && (await ssoRequired(db)));
  if (!signedIn.user.twoFactorEnabled && needsMfa && (await hasPassword(db, signedIn.user.id))) {
    return { kind: "mfa-setup", org: org.slug, login: member.hubLogin, name: member.displayName };
  }
  const hub = await hubSessionFor(db, org, signedIn.session.id, member, deps);
  const until = new Date(signedIn.session.expiresAt).toISOString();
  return {
    kind: "ok",
    session: {
      org: org.slug,
      token: hub?.token ?? "",
      login: hub?.login ?? member.hubLogin,
      name: member.displayName,
      admin: member.workspaceRole === "admin",
      expiresAt: hub && hub.expiresAt < until ? hub.expiresAt : until,
    },
  };
}
