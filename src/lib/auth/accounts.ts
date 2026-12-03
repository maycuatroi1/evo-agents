import { createHash } from "node:crypto";
import { and, eq, isNull, like, sql } from "drizzle-orm";
import type { Db } from "@/db/client";
import { authAccounts, authUsers, members, workspaceRole as workspaceRoleEnum } from "@/db/schema";
import { AccessError } from "../access/store";
import type { Identity } from "../hub";
import type { SignInProfile } from "../sso";
import type { Org } from "../tenant/context";
import { MIN_PASSWORD, type Auth } from "./instance";

// The link between a member of the organization (members, where roles and hub logins live) and their sign-in account
// (Better Auth's user). One account per member and per organization: an address in two organizations is two accounts,
// each in its organization's database.

type Role = (typeof workspaceRoleEnum.enumValues)[number];
type Member = typeof members.$inferSelect;

export const normalEmail = (email: string) => email.trim().toLowerCase();
export const validEmail = (email: string) => /^[^\s@]{1,64}@[^\s@]{1,190}\.[^\s@]{2,}$/.test(email) && email.length <= 254;

/** A handle the hub accepts, from a name or an address. */
export function handleFrom(raw: string): string {
  return (raw.split("@")[0] ?? raw).replace(/[^A-Za-z0-9-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 50) || "member";
}

/** The login the hub will give a new member, <handle>_<app>, made unique among the organization's members. */
export async function newHubLogin(db: Db, handle: string, app: string): Promise<string> {
  const taken = new Set(
    (await db.select({ l: members.hubLogin }).from(members).where(like(members.hubLogin, `${handle}%_${app}`))).map((r) => r.l),
  );
  for (let n = 1; ; n++) {
    const login = `${n === 1 ? handle : `${handle}-${n}`}_${app}`;
    if (!taken.has(login)) return login;
  }
}

/** A member with an email and password account: the path invitations and the organization's first admin take. The
 * address is verified by the mail Better Auth sends unless the caller already verified it. A sign-up gives the hash
 * of the password it kept (better-auth/crypto's, the one Better Auth checks) in place of the password. */
export async function createPasswordMember(
  db: Db,
  org: Pick<Org, "hubApp">,
  auth: Auth,
  input: { email: string; name: string; role: Role; emailVerified?: boolean } & ({ password: string } | { passwordHash: string }),
): Promise<{ userId: string; memberId: string; login: string }> {
  const email = normalEmail(input.email);
  if (!validEmail(email)) throw new AccessError(400, "this is not an email address");
  if ("password" in input && input.password.length < MIN_PASSWORD) throw new AccessError(400, `the password needs ${MIN_PASSWORD} characters or more`);
  const ctx = await auth.$context;
  if (await ctx.internalAdapter.findUserByEmail(email)) throw new AccessError(409, "this email already has an account");
  const name = input.name.trim().slice(0, 80) || email;
  const user = await ctx.internalAdapter.createUser({ email, name, emailVerified: input.emailVerified ?? false }, { method: "admin" });
  await ctx.internalAdapter.linkAccount({ userId: user.id, providerId: "credential", accountId: user.id, password: "password" in input ? await ctx.password.hash(input.password) : input.passwordHash });
  const [held] = await db.select().from(members).where(and(sql`lower(${members.email}) = ${email}`, isNull(members.authUserId)));
  if (held) {
    await db.update(members).set({ authUserId: user.id, status: held.status === "invited" ? "active" : held.status }).where(eq(members.id, held.id));
    return { userId: user.id, memberId: held.id, login: held.hubLogin };
  }
  const login = await newHubLogin(db, handleFrom(email), org.hubApp);
  const [m] = await db
    .insert(members)
    .values({ hubLogin: login, displayName: name, email, workspaceRole: input.role, status: "active", source: "invite", authUserId: user.id })
    .returning({ id: members.id });
  return { userId: user.id, memberId: m!.id, login };
}

/** The member an SSO sign-in stands for, found or made: by the hub subject fixed on their row, else by their address,
 * else (a member from before subjects were kept) by the login their handle had. Their subject is fixed here when it
 * is not yet. */
export async function memberForSso(db: Db, org: Pick<Org, "hubApp">, who: Identity, profile: SignInProfile): Promise<Member> {
  const email = profile.email ? normalEmail(profile.email) : null;
  const bySubject = (await db.select().from(members).where(eq(members.hubSubject, who.subject)))[0];
  const byEmail = !bySubject && email ? (await db.select().from(members).where(sql`lower(${members.email}) = ${email}`))[0] : undefined;
  const byLogin =
    !bySubject && !byEmail ? (await db.select().from(members).where(and(eq(members.hubLogin, `${who.login}_${org.hubApp}`), isNull(members.hubSubject))))[0] : undefined;
  const found = bySubject ?? byEmail ?? byLogin;
  if (found) {
    if (!found.hubSubject) {
      // A member of the legacy import gets here their IdP's `sub`, the subject the hub has known them by all along.
      await db.update(members).set({ hubSubject: who.subject, awaitsIdpSubject: false }).where(and(eq(members.id, found.id), isNull(members.hubSubject)));
      found.hubSubject = who.subject;
      found.awaitsIdpSubject = false;
    }
    return found;
  }
  const login = await newHubLogin(db, handleFrom(who.login), org.hubApp);
  const [m] = await db
    .insert(members)
    .values({ hubLogin: login, displayName: who.name || who.login, email, hubSubject: who.subject, source: "sso", status: "active" })
    .returning();
  return m!;
}

/** The sign-in account of an SSO member, linked on first use: the account of their address when they have one (a
 * password member signing in through SSO), else a new one. Its address counts as verified: the IdP vouched for it. */
export async function accountForSso(db: Db, auth: Auth, member: Member, who: Identity, profile: SignInProfile): Promise<string> {
  const ctx = await auth.$context;
  let userId = member.authUserId;
  if (!userId) {
    const email = profile.email
      ? normalEmail(profile.email)
      : `${handleFrom(who.login).toLowerCase()}.${createHash("sha256").update(who.subject).digest("hex").slice(0, 12)}@sso.invalid`;
    const existing = await ctx.internalAdapter.findUserByEmail(email);
    const user = existing?.user ?? (await ctx.internalAdapter.createUser({ email, name: who.name || member.displayName, emailVerified: true }, { method: "sso-oidc" }));
    userId = user.id;
    await db.update(members).set({ authUserId: userId }).where(eq(members.id, member.id));
    member.authUserId = userId;
  }
  const [linked] = await db
    .select({ id: authAccounts.id })
    .from(authAccounts)
    .where(and(eq(authAccounts.userId, userId), eq(authAccounts.providerId, "sso"), eq(authAccounts.accountId, who.subject)));
  if (!linked) await ctx.internalAdapter.linkAccount({ userId, providerId: "sso", accountId: who.subject });
  await db.update(authUsers).set({ emailVerified: true }).where(and(eq(authUsers.id, userId), eq(authUsers.emailVerified, false)));
  return userId;
}

/** Whether the account signs in with a password (and so falls under the organization's MFA policy). */
export async function hasPassword(db: Db, userId: string): Promise<boolean> {
  const [row] = await db
    .select({ id: authAccounts.id })
    .from(authAccounts)
    .where(and(eq(authAccounts.userId, userId), eq(authAccounts.providerId, "credential")));
  return !!row;
}
