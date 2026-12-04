import { sso } from "@better-auth/sso";
import { betterAuth, type BetterAuthPlugin } from "better-auth";
import { drizzleAdapter } from "better-auth/adapters/drizzle";
import { APIError, createAuthEndpoint, createAuthMiddleware, getSessionFromCtx } from "better-auth/api";
import { setSessionCookie } from "better-auth/cookies";
import { twoFactor } from "better-auth/plugins/two-factor";
import { eq, sql } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import type { Pool } from "pg";
import { z } from "zod";
import { RequestOrgPool, type Db } from "@/db/client";
import * as schema from "@/db/schema";
import {
  authAccounts,
  authRateLimits,
  authSessions,
  authSignInFailures,
  authTwoFactors,
  authUsers,
  authVerifications,
  members,
  ssoConnections,
  ssoProviders,
} from "@/db/schema";
import { IDP, syncAfter } from "../access/run-sync";
import { config, type Config } from "../config";
import { sameOrigin } from "../same-origin";
import { composeMail, mailer, type SendMail } from "../mail";
import type { Org } from "../tenant/context";
import { keyId } from "../tenant/keys";
import { authSecret, orgBaseUrl, orgKeyMaterial } from "./keys";
import { ssoRequired, SsoRegistry } from "./sso-connections";
import { resolveSsoUser } from "./sso-users";

// Each organization signs its people in with its own Better Auth instance: on its own database (users, password hashes,
// sessions, TOTP secrets), at its own subdomain, under a secret of its own key. The instance is built once per
// organization and process, and again when the organization's database or key changes.

export const BASE_PATH = "/api/auth";
export const MIN_PASSWORD = 10;
/** Failed password sign-ins for one address before it is locked, and for how long, whatever IP they come from. */
export const LOCKOUT = { failures: 5, windowMs: 15 * 60_000, lockMs: 15 * 60_000 };
const VERIFY_HOURS = 24;
const RESET_HOURS = 1;

export interface AuthDeps {
  config: Pick<Config, "rootDomain" | "sessionKey" | "publicScheme" | "publicPort">;
  sendMail: SendMail;
  now?: () => number;
  /** After a sign-in through the organization's SSO (the hub grants follow the roles its groups just gave). */
  afterSsoSignIn?: (db: Db) => Promise<void>;
}

/** The SSO plugin's routes that manage its own provider table, the domain verification and single logout: closed, so
 * no signed-in person may add an IdP of their own. An organization's connections are its admins', on the Access
 * screen. */
const CLOSED_SSO_PATHS = /^\/sso\/(?:register|update-provider|delete-provider|get-provider|providers|request-domain-verification|verify-domain|saml2\/logout\/|saml2\/sp\/slo\/)/;

/** The SSO plugin's routes: the connections are read again before each, and only these. */
const isSsoPath = (path: string) => path.startsWith("/sso/") || path === "/sign-in/sso";
const ssoPathOf = (url: string) => {
  try {
    const p = new URL(url).pathname;
    return p.startsWith(BASE_PATH) ? p.slice(BASE_PATH.length) : p;
  } catch {
    return "";
  }
};

const lower = (email: unknown) => (typeof email === "string" ? email.trim().toLowerCase() : "");

/** Locks an address after LOCKOUT.failures wrong passwords in LOCKOUT.windowMs, on top of the per-IP rate limit, and
 * adds the server-only endpoints the app's own sign-in paths use (an SSO sign-in makes a session the same way). */
function workspacePlugin(db: ReturnType<typeof orgAuthDb>, now: () => number, registry: SsoRegistry, afterSso?: (db: Db) => Promise<void>) {
  return {
    id: "creative-workspace",
    hooks: {
      before: [
        {
          matcher: (ctx) => CLOSED_SSO_PATHS.test(ctx.path ?? ""),
          handler: createAuthMiddleware(async () => {
            throw new APIError("NOT_FOUND", { message: "Not found" });
          }),
        },
        {
          // The connections as the database has them now, and a connection that is still off is an admin's test.
          matcher: (ctx) => isSsoPath(ctx.path ?? ""),
          handler: createAuthMiddleware(async (ctx) => {
            await registry.refresh();
            // A direct auth.api call (GET /api/auth/login) runs with the origins worked out once, before any connection
            // was read; trust the issuers' origins for this call, as the HTTP handler's request does.
            const trusted = ctx.context.trustedOrigins;
            const issuers = registry.origins().filter((o) => !trusted.includes(o));
            if (issuers.length) ctx.context.trustedOrigins = [...trusted, ...issuers];
            if (ctx.path !== "/sign-in/sso") return;
            const providerId = (ctx.body as { providerId?: unknown } | undefined)?.providerId;
            if (typeof providerId !== "string" || !registry.providers.some((p) => p.providerId === providerId)) {
              throw new APIError("NOT_FOUND", { message: "No such SSO connection", code: "SSO_NOT_FOUND" });
            }
            if (registry.isEnabled(providerId)) return;
            const session = await getSessionFromCtx(ctx);
            const [m] = session ? await db.select({ role: members.workspaceRole, status: members.status }).from(members).where(eq(members.authUserId, session.user.id)) : [];
            if (m?.role !== "admin" || m.status !== "active") {
              throw new APIError("FORBIDDEN", { message: "This SSO connection is not turned on", code: "SSO_DISABLED" });
            }
          }),
        },
        {
          matcher: (ctx) => ctx.path === "/sign-in/email",
          handler: createAuthMiddleware(async (ctx) => {
            const email = lower((ctx.body as { email?: unknown } | undefined)?.email);
            if (!email) return;
            const [row] = await db.select().from(authSignInFailures).where(eq(authSignInFailures.email, email));
            if (row?.lockedUntil && row.lockedUntil.getTime() > now()) {
              throw new APIError("TOO_MANY_REQUESTS", { message: "Too many failed sign-ins: try again later", code: "ACCOUNT_LOCKED" });
            }
          }),
        },
      ],
      after: [
        {
          matcher: (ctx) => (ctx.path ?? "").startsWith("/sso/callback/") || (ctx.path ?? "").startsWith("/sso/saml2/sp/acs/"),
          handler: createAuthMiddleware(async (ctx) => {
            if (ctx.context.newSession && afterSso) await afterSso(db as unknown as Db).catch(() => undefined);
          }),
        },
        {
          matcher: (ctx) => ctx.path === "/sign-in/email",
          handler: createAuthMiddleware(async (ctx) => {
            const email = lower((ctx.body as { email?: unknown } | undefined)?.email);
            if (!email) return;
            const returned = ctx.context.returned;
            const failed = returned instanceof APIError && returned.statusCode === 401;
            if (!failed) {
              if (!(returned instanceof APIError)) await db.delete(authSignInFailures).where(eq(authSignInFailures.email, email));
              return;
            }
            const at = new Date(now());
            const windowStart = new Date(now() - LOCKOUT.windowMs);
            const [row] = await db
              .insert(authSignInFailures)
              .values({ email, count: 1, windowStart: at })
              .onConflictDoUpdate({
                target: authSignInFailures.email,
                set: {
                  count: sql`case when ${authSignInFailures.windowStart} < ${windowStart} then 1 else ${authSignInFailures.count} + 1 end`,
                  windowStart: sql`case when ${authSignInFailures.windowStart} < ${windowStart} then ${at} else ${authSignInFailures.windowStart} end`,
                },
              })
              .returning();
            if (row && row.count >= LOCKOUT.failures) {
              await db
                .update(authSignInFailures)
                .set({ lockedUntil: new Date(now() + LOCKOUT.lockMs), count: 0, windowStart: at })
                .where(eq(authSignInFailures.email, email));
            }
          }),
        },
      ],
    },
    endpoints: {
      /** A session for a person the app has already identified (an SSO sign-in): never reachable over HTTP. */
      workspaceSignInAs: createAuthEndpoint(
        "/workspace/sign-in-as",
        { method: "POST", body: z.object({ userId: z.string() }), metadata: { SERVER_ONLY: true } },
        async (ctx) => {
          const user = await ctx.context.internalAdapter.findUserById(ctx.body.userId);
          if (!user) throw new APIError("NOT_FOUND", { message: "no such user" });
          const session = await ctx.context.internalAdapter.createSession(user.id);
          await setSessionCookie(ctx, { session, user });
          return ctx.json({ sessionId: session.id });
        },
      ),
    },
  } satisfies BetterAuthPlugin;
}

function orgAuthDb(org: Pick<Org, "slug" | "databaseUrl">) {
  // A pool of its own per call, so the organization's idle pool may be swept under a long-lived instance.
  return drizzle(new RequestOrgPool(Promise.resolve(org)) as unknown as Pool, { schema });
}

/** The organization's Better Auth instance. */
export function buildAuth(org: Org, deps: AuthDeps) {
  const now = deps.now ?? Date.now;
  const db = orgAuthDb(org);
  const baseURL = orgBaseUrl(org, deps.config);
  const registry = new SsoRegistry(() => db.select().from(ssoConnections), orgKeyMaterial(org, deps.config.sessionKey), `${baseURL}${BASE_PATH}`);
  const send = (kind: "verify" | "reset", hours: number) => async ({ user, url }: { user: { email: string; name: string }; url: string }) => {
    await deps.sendMail(composeMail(kind, user.email, { org: org.name, name: user.name || user.email, url, hours }));
  };
  const auth = betterAuth({
    appName: org.name,
    baseURL,
    basePath: BASE_PATH,
    secret: authSecret(org, deps.config.sessionKey),
    // The subdomain as configured, and the request's own origin when it is that organization's subdomain on another
    // port or scheme than WORKSPACE_PUBLIC_* say (a developer's machine). The OIDC issuer's origin too, from which the
    // SSO plugin fetches the discovery document and the keys (a provider on this machine is not public).
    trustedOrigins: async (request) => {
      if (request && isSsoPath(ssoPathOf(request.url))) await registry.refresh();
      const own = request && sameOrigin(request) ? [baseURL, request.headers.get("origin") ?? baseURL] : [baseURL];
      return [...own, ...registry.origins()];
    },
    telemetry: { enabled: false },
    database: drizzleAdapter(db, {
      provider: "pg",
      // The SSO plugin links an account to the member its resolver picks inside one transaction.
      transaction: true,
      schema: {
        user: authUsers,
        session: authSessions,
        account: authAccounts,
        verification: authVerifications,
        twoFactor: authTwoFactors,
        rateLimit: authRateLimits,
        ssoProvider: ssoProviders,
      },
    }),
    emailAndPassword: {
      enabled: true,
      // People join an organization by invitation or SSO, never by signing themselves up on its subdomain.
      disableSignUp: true,
      requireEmailVerification: true,
      minPasswordLength: MIN_PASSWORD,
      maxPasswordLength: 128,
      resetPasswordTokenExpiresIn: RESET_HOURS * 3600,
      revokeSessionsOnPasswordReset: true,
      sendResetPassword: send("reset", RESET_HOURS),
    },
    emailVerification: {
      sendOnSignIn: true,
      autoSignInAfterVerification: true,
      expiresIn: VERIFY_HOURS * 3600,
      sendVerificationEmail: send("verify", VERIFY_HOURS),
    },
    session: { expiresIn: 7 * 24 * 3600, updateAge: 24 * 3600 },
    databaseHooks: {
      session: {
        create: {
          // "SSO required": a session comes from the organization's SSO, or belongs to an admin.
          before: async (session, ctx) => {
            const path = ctx?.path ?? "";
            if (path.startsWith("/sso/") || path === "/workspace/sign-in-as") return;
            if (!(await ssoRequired(db))) return;
            const [m] = await db.select({ role: members.workspaceRole }).from(members).where(eq(members.authUserId, session.userId));
            if (m?.role === "admin") return;
            throw new APIError("FORBIDDEN", { message: "This organization signs in through its SSO", code: "SSO_REQUIRED" });
          },
        },
      },
    },
    rateLimit: {
      enabled: true,
      storage: "database",
      window: 60,
      max: 100,
      customRules: {
        "/sign-in/email": { window: 60, max: 10 },
        "/two-factor/*": { window: 60, max: 10 },
        "/request-password-reset": { window: 300, max: 5 },
        "/send-verification-email": { window: 300, max: 5 },
        "/change-password": { window: 60, max: 5 },
      },
    },
    advanced: {
      cookiePrefix: "cw",
      useSecureCookies: baseURL.startsWith("https:"),
      ipAddress: { ipAddressHeaders: ["x-forwarded-for", "x-real-ip"] },
    },
    plugins: [
      twoFactor({
        issuer: org.name,
        backupCodeOptions: { amount: 10, length: 10 },
        accountLockout: { enabled: true, maxFailedAttempts: 5, durationSeconds: 15 * 60 },
      }),
      workspacePlugin(db, now, registry, deps.afterSsoSignIn),
      sso({
        defaultSSO: registry.providers,
        // Members are made by the resolver, never by the plugin on its own.
        disableImplicitSignUp: true,
        resolveUser: (input) => resolveSsoUser(db as unknown as Db, org, registry, input),
        saml: { enableInResponseToValidation: true, allowIdpInitiated: false, requireTimestamps: true },
      }),
    ],
  });
  return Object.assign(auth, { ssoRegistry: registry });
}

export type Auth = ReturnType<typeof buildAuth>;

const instances = new Map<string, { fingerprint: string; auth: Auth }>();

/** The organization's instance, built on first use; mail goes through Mailgun with the platform's key. */
export function authFor(org: Org): Auth {
  const fingerprint = `${org.databaseUrl}|${org.dataKey ? keyId(org.dataKey) : "-"}|${org.name}`;
  const hit = instances.get(org.slug);
  if (hit && hit.fingerprint === fingerprint) return hit.auth;
  const cfg = config();
  const auth = buildAuth(org, {
    config: cfg,
    sendMail: mailer(cfg.mail, org.name),
    afterSsoSignIn: async (d) => void (await syncAfter(d, IDP, { quiet: true })),
  });
  instances.set(org.slug, { fingerprint, auth });
  return auth;
}
