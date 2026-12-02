import { randomBytes } from "node:crypto";
import type { Config } from "./config";
import { groupsOf } from "./access/model";
import type { Identity } from "./hub";

// Sign-in helpers shared by the SSO paths. Each organization's own SSO connections (OIDC, SAML) run in its Better Auth
// instance (src/lib/auth/instance.ts); what is left here is the local dev stand-in, which config refuses in production,
// and the mapping of an IdP's claims to the hub identity and the app's profile.

export function newState(): string {
  return randomBytes(16).toString("base64url");
}

/** The dev stand-in's sign-in page: straight back to the callback. */
export const devAuthorizeUrl = (state: string) => `/api/auth/callback?code=dev&state=${encodeURIComponent(state)}`;

/** The person's stable subject and a login handle the hub accepts (letters, digits, hyphens). */
export function toIdentity(claims: Record<string, unknown>): Identity {
  const subject = String(claims.sub ?? "");
  if (!subject) throw new Error("the sign-in gave no subject");
  const raw = String(claims.preferred_username ?? claims.email ?? subject).split("@")[0] ?? subject;
  const login = raw.replace(/[^A-Za-z0-9-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60) || "member";
  const name = typeof claims.name === "string" ? claims.name.trim().slice(0, 80) : "";
  return name ? { subject, login, name } : { subject, login };
}

/** What the app keeps of a sign-in besides the identity: the e-mail and the IdP groups (claim `groups`), which map to
 * roles on the Access screen. Neither is sent to the hub. */
export interface SignInProfile {
  email?: string;
  groups: string[];
}

export function profileOf(claims: Record<string, unknown>): SignInProfile {
  const email = typeof claims.email === "string" && claims.email.length <= 254 ? claims.email.trim() : "";
  return email ? { email, groups: groupsOf(claims) } : { groups: groupsOf(claims) };
}

/** The dev stand-in's person, from DEV_SSO_* (config allows "dev" in development and test only). */
export function devIdentity(cfg: Pick<Config, "devUser">): { who: Identity; profile: SignInProfile } {
  const claims = { sub: "dev-user", preferred_username: "dev", name: cfg.devUser.name, groups: cfg.devUser.groups };
  return { who: toIdentity(claims), profile: profileOf(claims) };
}
