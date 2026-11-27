import { randomBytes } from "node:crypto";
import type { Config } from "./config";
import { groupsOf } from "./access/model";
import type { Identity } from "./hub";

// Enterprise sign-in. "oidc" is an OpenID Connect authorization-code flow with the provider's userinfo endpoint;
// "dev" is a local stand-in that config refuses in production.

interface Discovery {
  authorization_endpoint: string;
  token_endpoint: string;
  userinfo_endpoint: string;
}

async function discover(issuer: string, f: typeof fetch): Promise<Discovery> {
  const res = await f(`${issuer.replace(/\/+$/, "")}/.well-known/openid-configuration`);
  if (!res.ok) throw new Error(`OIDC discovery failed (${res.status})`);
  return (await res.json()) as Discovery;
}

export function newState(): string {
  return randomBytes(16).toString("base64url");
}

export async function authorizeUrl(cfg: Config, state: string, f: typeof fetch = fetch): Promise<string> {
  if (cfg.sso === "dev") return `/api/auth/callback?code=dev&state=${encodeURIComponent(state)}`;
  const d = await discover(cfg.oidc.issuer, f);
  const q = new URLSearchParams({
    response_type: "code",
    client_id: cfg.oidc.clientId,
    redirect_uri: cfg.oidc.redirectUri,
    scope: "openid profile email",
    state,
  });
  return `${d.authorization_endpoint}?${q}`;
}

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

export async function identify(cfg: Config, code: string, f: typeof fetch = fetch): Promise<{ who: Identity; profile: SignInProfile }> {
  if (cfg.sso === "dev") {
    const claims = { sub: "dev-user", preferred_username: "dev", name: cfg.devUser.name, groups: cfg.devUser.groups };
    return { who: toIdentity(claims), profile: profileOf(claims) };
  }
  const d = await discover(cfg.oidc.issuer, f);
  const tokenRes = await f(d.token_endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "authorization_code",
      code,
      redirect_uri: cfg.oidc.redirectUri,
      client_id: cfg.oidc.clientId,
      client_secret: cfg.oidc.clientSecret,
    }),
  });
  if (!tokenRes.ok) throw new Error(`OIDC token exchange failed (${tokenRes.status})`);
  const { access_token } = (await tokenRes.json()) as { access_token: string };
  const info = await f(d.userinfo_endpoint, { headers: { Authorization: `Bearer ${access_token}` } });
  if (!info.ok) throw new Error(`OIDC userinfo failed (${info.status})`);
  const claims = (await info.json()) as Record<string, unknown>;
  return { who: toIdentity(claims), profile: profileOf(claims) };
}
