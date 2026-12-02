import { createHash } from "node:crypto";
import { hashPassword, verifyPassword } from "better-auth/crypto";
import { and, eq, gt, lt, sql } from "drizzle-orm";
import type { ControlDb } from "@/db/control/client";
import { platformAdmins, platformSessions } from "@/db/control/schema";
import { normalEmail, validEmail } from "../auth/accounts";
import { MIN_PASSWORD } from "../auth/instance";
import { KeyError, masterById, openSecret, randomSecret, sealSecret, type MasterKeys } from "../tenant/keys";
import { hit, type Limit } from "./rate-limit";
import { matchTotp, newTotpSecret, otpauthUri } from "./totp";

// The platform's admins and their sessions on the console. An admin is made only by `pnpm platform:admin` on a
// machine that reaches the control plane; nobody signs up as one. Signing in takes the address, the password and a
// TOTP code, each code good once; the session lives in a cookie of the root domain alone.

export const PLATFORM_COOKIE = "cw_platform";
export const SESSION_HOURS = 12;
/** Sign-in attempts for one address, and from one client address, per 15 minutes. */
export const SIGN_IN_LIMITS = { perEmail: { max: 5, windowMs: 15 * 60_000 } as Limit, perIp: { max: 20, windowMs: 15 * 60_000 } as Limit };

const totpPurpose = (adminId: string) => `platform-totp:${adminId}`;
const sha256 = (s: string) => createHash("sha256").update(s).digest("hex");

export class PlatformAuthError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "PlatformAuthError";
  }
}

/** Make a platform admin, or give an existing one a new password and TOTP secret. The otpauth:// address for their
 * authenticator app is returned once: it is not stored in the clear. */
export async function createPlatformAdmin(control: ControlDb, master: MasterKeys, input: { email: string; password: string }): Promise<{ id: string; otpauth: string }> {
  const email = normalEmail(input.email);
  if (!validEmail(email)) throw new PlatformAuthError(400, "this is not an email address");
  if (input.password.length < MIN_PASSWORD) throw new PlatformAuthError(400, `the password needs ${MIN_PASSWORD} characters or more`);
  if (!master.current) throw new KeyError("PLATFORM_MASTER_KEY is not set: no TOTP secret can be sealed");
  const passwordHash = await hashPassword(input.password);
  const [row] = await control
    .insert(platformAdmins)
    .values({ email, passwordHash, sealedTotpSecret: "" })
    .onConflictDoUpdate({ target: platformAdmins.email, set: { passwordHash, lastTotpStep: 0 } })
    .returning({ id: platformAdmins.id });
  const secret = newTotpSecret();
  await control
    .update(platformAdmins)
    .set({ sealedTotpSecret: sealSecret(master.current, totpPurpose(row!.id), secret) })
    .where(eq(platformAdmins.id, row!.id));
  await control.delete(platformSessions).where(eq(platformSessions.adminId, row!.id));
  return { id: row!.id, otpauth: otpauthUri(secret, email) };
}

function openTotp(master: MasterKeys, adminId: string, sealed: string): string {
  const key = masterById(master, sealed.slice(0, sealed.indexOf(".")));
  if (!key) throw new KeyError("the master key that sealed this admin's TOTP secret is not set");
  return openSecret(key, totpPurpose(adminId), sealed);
}

export interface SignInDeps {
  control: ControlDb;
  master: MasterKeys;
  now?: () => number;
}

/** Sign a platform admin in: the session's token (for the cookie) and when it ends. Any wrong field answers the same. */
export async function signInPlatform(deps: SignInDeps, input: { email: string; password: string; code: string }, ip: string): Promise<{ token: string; expiresAt: Date }> {
  const now = deps.now?.() ?? Date.now();
  const email = normalEmail(input.email);
  if (!(await hit(deps.control, `platform-login:ip:${ip}`, SIGN_IN_LIMITS.perIp, now)) || !(await hit(deps.control, `platform-login:email:${email}`, SIGN_IN_LIMITS.perEmail, now)))
    throw new PlatformAuthError(429, "too many attempts: try again later");
  const refused = new PlatformAuthError(401, "the email, password or code is wrong");
  const [admin] = await deps.control.select().from(platformAdmins).where(eq(platformAdmins.email, email));
  if (!admin || !admin.sealedTotpSecret) {
    await hashPassword(input.password); // the same work whether the address exists or not
    throw refused;
  }
  if (!(await verifyPassword({ hash: admin.passwordHash, password: input.password }))) throw refused;
  const step = matchTotp(openTotp(deps.master, admin.id, admin.sealedTotpSecret), input.code, now);
  if (step === null) throw refused;
  // The code's step must be later than the last one used: a code seen once is spent, also by a sign-in racing this one.
  const claimed = await deps.control
    .update(platformAdmins)
    .set({ lastTotpStep: step })
    .where(and(eq(platformAdmins.id, admin.id), lt(platformAdmins.lastTotpStep, step)))
    .returning({ id: platformAdmins.id });
  if (!claimed.length) throw refused;
  const token = randomSecret(32);
  const expiresAt = new Date(now + SESSION_HOURS * 3_600_000);
  await deps.control.delete(platformSessions).where(lt(platformSessions.expiresAt, new Date(now)));
  await deps.control.insert(platformSessions).values({ tokenHash: sha256(token), adminId: admin.id, expiresAt });
  return { token, expiresAt };
}

/** The platform admin a session token stands for, or null. */
export async function platformAdminOf(control: ControlDb, token: string | undefined, now: number = Date.now()): Promise<{ id: string; email: string } | null> {
  if (!token) return null;
  const [row] = await control
    .select({ id: platformAdmins.id, email: platformAdmins.email })
    .from(platformSessions)
    .innerJoin(platformAdmins, eq(platformAdmins.id, platformSessions.adminId))
    .where(and(eq(platformSessions.tokenHash, sha256(token)), gt(platformSessions.expiresAt, sql`${new Date(now).toISOString()}::timestamptz`)));
  return row ?? null;
}

/** End a session. */
export async function signOutPlatform(control: ControlDb, token: string | undefined): Promise<void> {
  if (token) await control.delete(platformSessions).where(eq(platformSessions.tokenHash, sha256(token)));
}
