import { createHash } from "node:crypto";
import { hashPassword } from "better-auth/crypto";
import { and, eq, sql } from "drizzle-orm";
import { orgDb } from "@/db/client";
import type { ControlDb } from "@/db/control/client";
import { orgSignups, orgs } from "@/db/control/schema";
import { createPasswordMember, normalEmail, validEmail } from "../auth/accounts";
import { MIN_PASSWORD, type Auth } from "../auth/instance";
import { composeMail, type SendMail } from "../mail";
import { runInOrg, type Org } from "../tenant/context";
import { pgDirectory } from "../tenant/directory";
import { SLUG } from "../tenant/host";
import { randomSecret } from "../tenant/keys";
import { createOrg, provisionOrg, type ProvisionDeps } from "../tenant/provision";
import { hit, type Limit } from "./rate-limit";

// Signing an organization up on the root domain. A person gives the organization's name and slug, their address and a
// password; the slug is held at once (an organization in status pending_verification, nothing provisioned) and a link
// goes to the address. Opening it provisions the organization (its data key, database, bucket), makes the person its
// first admin with the password they gave, and leaves the organization pending_approval: its workspace opens, and its
// AI stays closed until the platform approves it (src/lib/platform/approve.ts).

/** Names a slug may not take: the root domain's own hosts and paths, and names a person could mistake for the
 * platform's. */
export const RESERVED_SLUGS: ReadonlySet<string> = new Set([
  "www", "api", "admin", "admins", "administrator", "platform", "mail", "email", "smtp", "imap", "pop", "pop3", "mx",
  "auth", "oauth", "sso", "login", "logout", "signin", "signup", "register", "account", "accounts", "static", "assets",
  "cdn", "media", "files", "img", "images", "app", "apps", "hub", "root", "system", "internal", "support", "help", "docs",
  "status", "health", "metrics", "monitor", "console", "dashboard", "billing", "pay", "payments", "dev", "staging",
  "stage", "test", "tests", "demo", "beta", "preview", "sandbox", "ns", "ns1", "ns2", "dns", "ftp", "sftp", "vpn",
  "webmail", "blog", "news", "security", "abuse", "postmaster", "hostmaster", "webmaster", "noreply", "no-reply",
  "start", "localhost", "evo", "creative", "workspace", "cw",
]);

/** How long a sign-up's link is good for. */
export const SIGNUP_HOURS = 24;
/** Sign-ups from one address of the client, and to one email address, per hour. */
export const SIGNUP_LIMITS = { perIp: { max: 5, windowMs: 3_600_000 } as Limit, perEmail: { max: 3, windowMs: 3_600_000 } as Limit };

export class SignupError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = "SignupError";
  }
}

export interface SignupInput {
  name: string;
  slug: string;
  email: string;
  password: string;
  adminName?: string;
}

/** Why a slug cannot be had, or null: its form (the hub's rule for app names under cw-) or a reserved name. */
export function slugProblem(slug: string): "invalid" | "reserved" | null {
  if (!SLUG.test(slug) || slug.endsWith("-") || slug.includes("--")) return "invalid";
  if (RESERVED_SLUGS.has(slug)) return "reserved";
  return null;
}

/** The sign-up's fields checked and normalised, or a SignupError naming the first one wrong. */
export function checkSignup(input: SignupInput): Required<SignupInput> {
  const name = input.name.trim().replace(/\s+/g, " ");
  const slug = input.slug.trim().toLowerCase();
  const email = normalEmail(input.email);
  if (name.length < 2 || name.length > 80) throw new SignupError(400, "name", "the organization's name is 2 to 80 characters");
  const bad = slugProblem(slug);
  if (bad === "invalid") throw new SignupError(400, "slug", "a slug is 2 to 36 lower-case letters, digits or single hyphens, starting with a letter");
  if (bad === "reserved") throw new SignupError(409, "slug_reserved", "this slug is reserved");
  if (!validEmail(email)) throw new SignupError(400, "email", "this is not an email address");
  if (input.password.length < MIN_PASSWORD || input.password.length > 256)
    throw new SignupError(400, "password", `the password needs ${MIN_PASSWORD} characters or more`);
  const adminName = (input.adminName ?? "").trim().slice(0, 80) || email.split("@")[0]!;
  return { name, slug, email, password: input.password, adminName };
}

export const tokenHash = (token: string) => createHash("sha256").update(token).digest("hex");

export interface StartDeps {
  control: ControlDb;
  sendMail: SendMail;
  /** The root domain as a browser reaches it, e.g. https://example.com: the link is built on it. */
  rootUrl: string;
  now?: () => number;
}

/** Hold the slug and mail the link. The slug of an organization whose sign-up was never verified, its link expired
 * and nothing provisioned, is free again. */
export async function startSignup(deps: StartDeps, input: SignupInput, ip: string): Promise<{ slug: string }> {
  const now = deps.now?.() ?? Date.now();
  const f = checkSignup(input);
  if (!(await hit(deps.control, `signup:ip:${ip}`, SIGNUP_LIMITS.perIp, now)) || !(await hit(deps.control, `signup:email:${f.email}`, SIGNUP_LIMITS.perEmail, now)))
    throw new SignupError(429, "rate_limited", "too many sign-ups: try again later");
  const made = await createOrg(deps.control, { slug: f.slug, name: f.name, status: "pending_verification" });
  if (!made.created) {
    const [org] = await deps.control.select().from(orgs).where(eq(orgs.id, made.id));
    const [held] = await deps.control.select({ expiresAt: orgSignups.expiresAt }).from(orgSignups).where(eq(orgSignups.orgId, made.id));
    // A held slug without its sign-up row is one being signed up this instant, or one whose first run failed before
    // the row was written: free once an hour has passed.
    const lapsed = held ? held.expiresAt.getTime() <= now : !!org && org.createdAt.getTime() <= now - 3_600_000;
    const stale = org?.status === "pending_verification" && org.provisioned.length === 0 && lapsed;
    if (!stale) throw new SignupError(409, "slug_taken", "this slug is taken");
    await deps.control.delete(orgSignups).where(eq(orgSignups.orgId, made.id));
    await deps.control.update(orgs).set({ name: f.name, updatedAt: sql`now()` }).where(eq(orgs.id, made.id));
  }
  const token = randomSecret(32);
  await deps.control.insert(orgSignups).values({
    orgId: made.id,
    email: f.email,
    adminName: f.adminName,
    passwordHash: await hashPassword(f.password),
    tokenHash: tokenHash(token),
    expiresAt: new Date(now + SIGNUP_HOURS * 3_600_000),
  });
  const url = `${deps.rootUrl.replace(/\/+$/, "")}/signup/verify?token=${encodeURIComponent(token)}`;
  await deps.sendMail(composeMail("verify", f.email, { org: f.name, name: f.adminName, url, hours: SIGNUP_HOURS }));
  return { slug: f.slug };
}

export interface VerifyDeps {
  provision: ProvisionDeps;
  /** The organization's Better Auth instance, which makes its first admin's account. */
  auth(org: Org): Auth;
  /** After the status changed: drop the directory's cached record of the slug. */
  forget?(slug: string): void;
  now?: () => number;
}

/** Verify the address of a sign-up: provision the organization, make the person its admin, and leave it waiting for
 * the platform's approval. A run that fails part way keeps the link good: opening it again finishes the rest. */
export async function verifySignup(deps: VerifyDeps, token: string): Promise<{ slug: string; name: string }> {
  const { control, master } = deps.provision;
  const now = deps.now?.() ?? Date.now();
  const [signup] = await control.select().from(orgSignups).where(eq(orgSignups.tokenHash, tokenHash(token)));
  if (!signup) throw new SignupError(404, "token", "this link is not valid, or was used already");
  if (signup.expiresAt.getTime() <= now) throw new SignupError(410, "token_expired", "this link has expired: sign up again");
  const [row] = await control.select({ slug: orgs.slug, status: orgs.status }).from(orgs).where(eq(orgs.id, signup.orgId));
  if (!row) throw new SignupError(404, "token", "this link is not valid, or was used already");
  await provisionOrg(deps.provision, row.slug);
  const org = await pgDirectory(control, master).bySlug(row.slug);
  if (!org?.databaseUrl) throw new Error(`${row.slug}: the organization has no database after provisioning`);
  await runInOrg(org, async () => {
    const auth = deps.auth(org);
    const ctx = await auth.$context;
    if (await ctx.internalAdapter.findUserByEmail(signup.email)) return;
    await createPasswordMember(orgDb(org), org, auth, {
      email: signup.email,
      name: signup.adminName,
      passwordHash: signup.passwordHash,
      role: "admin",
      emailVerified: true,
    });
  });
  await control
    .update(orgs)
    .set({ status: "pending_approval", updatedAt: sql`now()` })
    .where(and(eq(orgs.id, signup.orgId), eq(orgs.status, "pending_verification")));
  await control.delete(orgSignups).where(eq(orgSignups.orgId, signup.orgId));
  deps.forget?.(row.slug);
  return { slug: row.slug, name: org.name };
}
