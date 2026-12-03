import { createHash, hkdfSync } from "node:crypto";
import type { Config } from "../config";
import type { Org } from "../tenant/context";
import { orgHost } from "../tenant/host";

// What an organization's sign-in is keyed and addressed by. Its Better Auth secret (cookie signatures, the TOTP secrets'
// encryption) is derived from the organization's own data key, so a cookie or a TOTP secret of one organization means
// nothing to another. An organization without a data key (one made before keys, or in a test) derives it from
// SESSION_KEY and its id instead: still its own.

type KeyedOrg = Pick<Org, "id" | "dataKey">;

/** The key material of an organization: its data key, else SESSION_KEY hashed. */
export function orgKeyMaterial(org: KeyedOrg, sessionKey: string): Buffer {
  return org.dataKey ?? createHash("sha256").update(`session-key:${sessionKey}`).digest();
}

/** 32 bytes for `purpose`, of the organization's key alone. */
export function orgSubkey(org: KeyedOrg, sessionKey: string, purpose: string): Buffer {
  return Buffer.from(hkdfSync("sha256", orgKeyMaterial(org, sessionKey), "cw-better-auth", `${purpose}:${org.id}`, 32));
}

/** The organization's Better Auth secret. */
export function authSecret(org: KeyedOrg, sessionKey: string): string {
  return orgSubkey(org, sessionKey, "better-auth").toString("hex");
}

/** The organization's subdomain as a browser reaches it: sign-in links and origin checks are built from it. */
export function orgBaseUrl(org: Pick<Org, "slug">, cfg: Pick<Config, "rootDomain" | "publicScheme" | "publicPort">): string {
  const scheme = cfg.publicScheme ?? (process.env.NODE_ENV === "production" ? "https" : "http");
  return `${scheme}://${orgHost(org.slug, cfg.rootDomain)}${cfg.publicPort ? `:${cfg.publicPort}` : ""}`;
}
