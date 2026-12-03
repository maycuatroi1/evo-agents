import { createHmac, randomBytes } from "node:crypto";
import { and, desc, eq, gt, isNull, sql } from "drizzle-orm";
import type { Role } from "@/db/access";
import type { Db } from "@/db/client";
import { invites, members, spaceMembers, spaces } from "@/db/schema";
import type { WorkspaceRole } from "../access/model";
import { AccessError, audit, type Actor } from "../access/store";
import { composeMail, type SendMail } from "../mail";
import type { Org } from "../tenant/context";
import { createPasswordMember, handleFrom, newHubLogin, normalEmail, validEmail } from "./accounts";
import type { Auth } from "./instance";
import { orgSubkey } from "./keys";
import { ssoRequired } from "./sso-connections";

// Invitations by email. An admin names the address, the workspace role and, if they like, a brand space with its role;
// the person gets a link to the organization's own subdomain, good once and for INVITE_DAYS. The link's token is kept
// only as an HMAC under the organization's key, in the organization's own database: on another organization's
// subdomain it matches nothing. The person sets a password there, or, when the organization requires SSO, signs in
// through it (their address finds the member the invitation holds). An admin revokes an invitation not yet accepted.
// Each of these writes one row of the audit log.

export const INVITE_DAYS = 7;
const DAY = 86_400_000;

type KeyedOrg = Pick<Org, "id" | "dataKey" | "hubApp" | "name">;
type By = Pick<Actor, "login" | "name">;
type InviteRow = typeof invites.$inferSelect;

export const inviteHash = (org: Pick<Org, "id" | "dataKey">, sessionKey: string, token: string) =>
  createHmac("sha256", orgSubkey(org, sessionKey, "invite")).update(token).digest("hex");

export interface InviteDeps {
  sessionKey: string;
  /** The organization's subdomain, where the link points. */
  baseUrl: string;
  sendMail: SendMail;
  now?: () => number;
}

export interface InviteInput {
  email: string;
  name?: string;
  role: WorkspaceRole;
  /** A brand space's slug, with the role the person gets in it. */
  space?: string | null;
  spaceRole?: Role | null;
}

/** Invite a person: the member row held for them, their space role, the invitation, its audit row, then the mail. */
export async function createInvite(db: Db, org: KeyedOrg, deps: InviteDeps, by: By, input: InviteInput): Promise<{ id: string; url: string; expiresAt: Date }> {
  const now = deps.now?.() ?? Date.now();
  const email = normalEmail(input.email);
  if (!validEmail(email)) throw new AccessError(400, "this is not an email address");
  const name = (input.name ?? "").trim().slice(0, 80);
  let space: { id: string; slug: string } | undefined;
  if (input.space) {
    if (!input.spaceRole) throw new AccessError(400, "a brand space needs a role in it");
    [space] = await db.select({ id: spaces.id, slug: spaces.slug }).from(spaces).where(eq(spaces.slug, input.space));
    if (!space) throw new AccessError(404, `no brand space ${input.space}`);
  }
  const [held] = await db.select().from(members).where(sql`lower(${members.email}) = ${email}`);
  if (held && held.status !== "invited") throw new AccessError(409, "this email is already a member");
  const [open] = await db
    .select({ id: invites.id })
    .from(invites)
    .where(and(eq(invites.email, email), isNull(invites.acceptedAt), isNull(invites.revokedAt), gt(invites.expiresAt, new Date(now))));
  if (open) throw new AccessError(409, "this email already has an open invitation");
  const login = held?.hubLogin ?? (await newHubLogin(db, handleFrom(email), org.hubApp));
  const token = randomBytes(32).toString("base64url");
  const expiresAt = new Date(now + INVITE_DAYS * DAY);
  const id = await db.transaction(async (tx) => {
    const [m] = held
      ? await tx
          .update(members)
          .set({ workspaceRole: input.role, source: "invite", ...(name ? { displayName: name } : {}) })
          .where(eq(members.id, held.id))
          .returning({ id: members.id })
      : await tx
          .insert(members)
          .values({ hubLogin: login, displayName: name || email, email, workspaceRole: input.role, status: "invited", source: "invite" })
          .returning({ id: members.id });
    if (space && input.spaceRole) {
      await tx
        .insert(spaceMembers)
        .values({ spaceId: space.id, memberId: m!.id, role: input.spaceRole, viaSso: false })
        .onConflictDoUpdate({ target: [spaceMembers.spaceId, spaceMembers.memberId], set: { role: input.spaceRole, viaSso: false } });
    }
    const [row] = await tx
      .insert(invites)
      .values({
        tokenHash: inviteHash(org, deps.sessionKey, token),
        email,
        name,
        workspaceRole: input.role,
        spaceId: space?.id ?? null,
        spaceRole: space ? input.spaceRole! : null,
        memberId: m!.id,
        invitedBy: by.login,
        expiresAt,
      })
      .returning({ id: invites.id });
    await audit(tx, {
      actor: by,
      category: "access",
      action: "user.invite",
      target: `${email}, ${input.role}${space ? `, ${space.slug} ${input.spaceRole}` : ""}`,
      result: "ok",
      detail: { invite: row!.id, expiresAt: expiresAt.toISOString() },
    });
    return row!.id;
  });
  const url = `${deps.baseUrl}/invite/${token}`;
  await deps.sendMail(composeMail("invite", email, { org: org.name, name: name || email, url, hours: INVITE_DAYS * 24 }));
  return { id, url, expiresAt };
}

export type InviteStatus = "open" | "accepted" | "revoked" | "expired";

export interface InviteView {
  id: string;
  email: string;
  name: string;
  role: WorkspaceRole;
  space: string | null;
  spaceRole: Role | null;
  invitedBy: string;
  createdAt: string;
  expiresAt: string;
  status: InviteStatus;
}

const statusOf = (r: Pick<InviteRow, "acceptedAt" | "revokedAt" | "expiresAt">, now: number): InviteStatus =>
  r.acceptedAt ? "accepted" : r.revokedAt ? "revoked" : r.expiresAt.getTime() <= now ? "expired" : "open";

/** The invitations of the last 90 days, newest first. */
export async function listInvites(db: Db, now = Date.now()): Promise<InviteView[]> {
  const rows = await db
    .select({ i: invites, space: spaces.slug })
    .from(invites)
    .leftJoin(spaces, eq(spaces.id, invites.spaceId))
    .where(gt(invites.createdAt, new Date(now - 90 * DAY)))
    .orderBy(desc(invites.createdAt));
  return rows.map(({ i, space }) => ({
    id: i.id,
    email: i.email,
    name: i.name,
    role: i.workspaceRole,
    space: space ?? null,
    spaceRole: i.spaceRole,
    invitedBy: i.invitedBy,
    createdAt: i.createdAt.toISOString(),
    expiresAt: i.expiresAt.toISOString(),
    status: statusOf(i, now),
  }));
}

/** Revoke an invitation not yet accepted: its link stops working, and the member row it held goes. */
export async function revokeInvite(db: Db, by: By, id: string): Promise<void> {
  await db.transaction(async (tx) => {
    const [row] = await tx.select().from(invites).where(eq(invites.id, id)).for("update");
    if (!row) throw new AccessError(404, "no such invitation");
    if (row.acceptedAt) throw new AccessError(409, "this invitation is already accepted");
    if (row.revokedAt) throw new AccessError(409, "this invitation is already revoked");
    await tx.update(invites).set({ revokedAt: new Date() }).where(eq(invites.id, id));
    if (row.memberId) {
      await tx.delete(members).where(and(eq(members.id, row.memberId), eq(members.status, "invited"), isNull(members.authUserId)));
    }
    await audit(tx, { actor: by, category: "access", action: "invite.revoke", target: `${row.email}, ${row.workspaceRole}`, result: "ok", detail: { invite: id } });
  });
}

/** The open invitation a link stands for on this organization's subdomain, or a 404: unknown here, used, revoked or
 * expired all read the same. */
export async function openInvite(db: Db, org: Pick<Org, "id" | "dataKey">, sessionKey: string, token: string, now = Date.now()): Promise<InviteRow> {
  if (!/^[A-Za-z0-9_-]{20,100}$/.test(token)) throw new AccessError(404, "this invitation link is not valid");
  const [row] = await db.select().from(invites).where(eq(invites.tokenHash, inviteHash(org, sessionKey, token)));
  if (!row || statusOf(row, now) !== "open") throw new AccessError(404, "this invitation link is not valid");
  return row;
}

/** What the invitation page shows: the address, the role, and whether the person goes through SSO. An admin's
 * invitation may set a password even then: admins keep one, with TOTP. */
export async function invitePage(db: Db, org: Pick<Org, "id" | "dataKey" | "name">, sessionKey: string, token: string, now = Date.now()) {
  const row = await openInvite(db, org, sessionKey, token, now);
  const sso = await ssoRequired(db);
  return { org: org.name, email: row.email, name: row.name, role: row.workspaceRole, expiresAt: row.expiresAt.toISOString(), sso: sso && row.workspaceRole !== "admin" };
}

/** Accept an invitation with a password: the link is used up first, so it works once even when two tabs race; the
 * account is made with the address verified (the link came to it), on the member row the invitation held. */
export async function acceptInvite(
  db: Db,
  org: KeyedOrg,
  auth: Auth,
  sessionKey: string,
  token: string,
  input: { name?: string; password: string },
  now = Date.now(),
): Promise<{ userId: string; email: string }> {
  const row = await openInvite(db, org, sessionKey, token, now);
  if (row.workspaceRole !== "admin" && (await ssoRequired(db))) throw new AccessError(409, "this organization signs in through its SSO: continue with SSO");
  const [claimed] = await db
    .update(invites)
    .set({ acceptedAt: new Date(now) })
    .where(and(eq(invites.id, row.id), isNull(invites.acceptedAt), isNull(invites.revokedAt), gt(invites.expiresAt, new Date(now))))
    .returning({ id: invites.id });
  if (!claimed) throw new AccessError(404, "this invitation link is not valid");
  const name = input.name?.trim().slice(0, 80) || row.name || row.email;
  let made: { userId: string; memberId: string };
  try {
    made = await createPasswordMember(db, org, auth, { email: row.email, name, password: input.password, role: row.workspaceRole, emailVerified: true });
  } catch (e) {
    await db.update(invites).set({ acceptedAt: null }).where(eq(invites.id, row.id));
    throw e;
  }
  await db.transaction(async (tx) => {
    await tx.update(members).set({ displayName: name }).where(eq(members.id, made.memberId));
    await audit(tx, { actor: { login: row.email, name }, category: "access", action: "user.accept", target: `${row.email}, ${row.workspaceRole}`, result: "ok", detail: { invite: row.id } });
  });
  return { userId: made.userId, email: row.email };
}
