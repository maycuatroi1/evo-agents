import { eq, inArray, ne, sql } from "drizzle-orm";
import type { SSOOptions } from "@better-auth/sso";
import type { Db } from "@/db/client";
import { authPolicy, authSessions, members, ssoConnections, type SsoTestResult } from "@/db/schema";
import { AccessError, audit, type Actor } from "../access/store";
import { openSecret, sealSecret } from "../tenant/keys";

// An organization's own identity providers, set on its Access screen: one OIDC connection (issuer, client id, client
// secret) and one SAML 2.0 connection (the IdP's metadata). A connection is tested by an admin while it is off, and
// people sign in through it once it is on. The client secret is sealed under the organization's data key and opened
// only to build the organization's Better Auth instance.

export type ConnectionId = "oidc" | "saml";
export const CONNECTION_IDS: readonly ConnectionId[] = ["oidc", "saml"];
export const isConnectionId = (v: unknown): v is ConnectionId => v === "oidc" || v === "saml";

type Row = typeof ssoConnections.$inferSelect;
type DefaultSSO = NonNullable<SSOOptions["defaultSSO"]>[number];
type By = Pick<Actor, "login" | "name">;

export const secretPurpose = (id: ConnectionId) => `sso-client-secret:${id}`;

/** What the organization's IdP needs from it: the OIDC redirect URI, and the SAML SP entity ID and ACS URL. `authBase`
 * is the organization's base URL with the auth path, as Better Auth's baseURL. */
export function spUrls(authBase: string) {
  return {
    oidcRedirectUri: `${authBase}/sso/callback/oidc`,
    samlEntityId: `${authBase}/sso/saml2/sp/metadata?providerId=saml`,
    samlAcsUrl: `${authBase}/sso/saml2/sp/acs/saml`,
  };
}

/** The address an issuer may have: https, or http on this machine (a developer's or a test's provider). */
export function validIssuer(raw: string): string | null {
  let u: URL;
  try {
    u = new URL(raw.trim());
  } catch {
    return null;
  }
  const local = u.hostname === "localhost" || u.hostname === "127.0.0.1" || u.hostname === "[::1]";
  if (u.protocol !== "https:" && !(u.protocol === "http:" && local)) return null;
  if (u.search || u.hash || u.username || u.password) return null;
  return u.toString().replace(/\/+$/, "");
}

/** A first check of pasted IdP metadata: one IdP descriptor with a signing certificate and a sign-on URL. The SAML
 * library reads it in full at the first sign-in, and a test sign-in proves it. */
export function checkIdpMetadata(xml: string): string | null {
  const x = xml.trim();
  if (x.length > 100_000) return "the metadata is too long";
  if (!/<(?:\w+:)?EntityDescriptor\b[^>]*\bentityID="[^"]+"/.test(x)) return "the metadata has no EntityDescriptor with an entityID";
  if (!/<(?:\w+:)?IDPSSODescriptor\b/.test(x)) return "the metadata has no IDPSSODescriptor";
  if (!/<(?:\w+:)?X509Certificate>\s*[A-Za-z0-9+/=\s]+<\/(?:\w+:)?X509Certificate>/.test(x)) return "the metadata has no signing certificate";
  if (!/<(?:\w+:)?SingleSignOnService\b[^>]*\bLocation="https?:\/\/[^"]+"/.test(x)) return "the metadata has no SingleSignOnService";
  if (/<!DOCTYPE|<!ENTITY/i.test(x)) return "the metadata may not declare a DOCTYPE or entities";
  return null;
}

export interface ConnectionView {
  id: ConnectionId;
  issuer: string | null;
  clientId: string | null;
  /** Whether a client secret is stored: the secret itself never leaves the server. */
  hasSecret: boolean;
  idpMetadata: string | null;
  enabled: boolean;
  lastTest: SsoTestResult | null;
  updatedBy: string;
  updatedAt: string;
}

const view = (r: Row): ConnectionView => ({
  id: r.id,
  issuer: r.issuer,
  clientId: r.clientId,
  hasSecret: !!r.clientSecretSealed,
  idpMetadata: r.idpMetadata,
  enabled: r.enabled,
  lastTest: r.lastTest ?? null,
  updatedBy: r.updatedBy,
  updatedAt: r.updatedAt.toISOString(),
});

export async function listConnections(db: Db): Promise<ConnectionView[]> {
  const rows = await db.select().from(ssoConnections);
  return CONNECTION_IDS.flatMap((id) => rows.filter((r) => r.id === id).map(view));
}

/** Save the OIDC connection. A new secret replaces the stored one; none keeps it. A change of issuer, client or
 * secret turns the connection off until a new test passes. */
export async function saveOidc(db: Db, key: Buffer, by: By, input: { issuer: string; clientId: string; clientSecret?: string | null }): Promise<void> {
  const issuer = validIssuer(input.issuer);
  if (!issuer) throw new AccessError(400, "the issuer must be an https URL");
  const clientId = input.clientId.trim();
  if (!clientId || clientId.length > 300) throw new AccessError(400, "the client id is required");
  const secret = input.clientSecret?.trim() || null;
  if (secret && secret.length > 1000) throw new AccessError(400, "the client secret is too long");
  await db.transaction(async (tx) => {
    const [held] = await tx.select().from(ssoConnections).where(eq(ssoConnections.id, "oidc"));
    if (!secret && !held?.clientSecretSealed) throw new AccessError(400, "the client secret is required");
    const sealed = secret ? sealSecret(key, secretPurpose("oidc"), secret) : held!.clientSecretSealed;
    const changed = !held || held.issuer !== issuer || held.clientId !== clientId || !!secret;
    const values = { issuer, clientId, clientSecretSealed: sealed, updatedBy: by.login, updatedAt: new Date(), ...(changed ? { enabled: false, lastTest: null } : {}) };
    await tx
      .insert(ssoConnections)
      .values({ id: "oidc", ...values })
      .onConflictDoUpdate({ target: ssoConnections.id, set: values });
    await audit(tx, { actor: by, category: "access", action: "sso.save", target: `OIDC ${issuer}`, result: "ok", detail: { clientId, secretChanged: !!secret } });
  });
}

/** Save the SAML connection from the IdP's metadata. A change turns it off until a new test passes. */
export async function saveSaml(db: Db, by: By, input: { idpMetadata: string }): Promise<void> {
  const metadata = input.idpMetadata.trim();
  const problem = checkIdpMetadata(metadata);
  if (problem) throw new AccessError(400, problem);
  const entityId = /\bentityID="([^"]+)"/.exec(metadata)![1]!;
  await db.transaction(async (tx) => {
    const [held] = await tx.select().from(ssoConnections).where(eq(ssoConnections.id, "saml"));
    const changed = !held || held.idpMetadata !== metadata;
    const values = { issuer: entityId, idpMetadata: metadata, updatedBy: by.login, updatedAt: new Date(), ...(changed ? { enabled: false, lastTest: null } : {}) };
    await tx
      .insert(ssoConnections)
      .values({ id: "saml", ...values })
      .onConflictDoUpdate({ target: ssoConnections.id, set: values });
    await audit(tx, { actor: by, category: "access", action: "sso.save", target: `SAML ${entityId}`, result: "ok" });
  });
}

/** Turn a connection on (only after a passed test) or off. Turning off the last one also lifts "SSO required". */
export async function setConnectionEnabled(db: Db, by: By, id: ConnectionId, on: boolean): Promise<void> {
  await db.transaction(async (tx) => {
    const [held] = await tx.select().from(ssoConnections).where(eq(ssoConnections.id, id));
    if (!held) throw new AccessError(404, "this connection is not set up");
    if (on && !held.lastTest?.ok) throw new AccessError(409, "test a sign-in through this connection before turning it on");
    await tx.update(ssoConnections).set({ enabled: on, updatedBy: by.login, updatedAt: new Date() }).where(eq(ssoConnections.id, id));
    await audit(tx, { actor: by, category: "access", action: on ? "sso.enable" : "sso.disable", target: `${id.toUpperCase()} ${held.issuer ?? ""}`.trim(), result: "ok" });
    if (!on) {
      const [other] = await tx.select({ id: ssoConnections.id }).from(ssoConnections).where(sql`${ssoConnections.enabled} and ${ne(ssoConnections.id, id)}`);
      if (!other) await tx.update(authPolicy).set({ ssoRequired: false, updatedBy: by.login, updatedAt: new Date() }).where(eq(authPolicy.id, 1));
    }
  });
}

/** Keep what a test sign-in brought back, for the admin to read on the Access screen. */
export async function recordTest(db: Db, id: ConnectionId, result: SsoTestResult): Promise<void> {
  await db.transaction(async (tx) => {
    await tx.update(ssoConnections).set({ lastTest: result }).where(eq(ssoConnections.id, id));
    await audit(tx, {
      actor: { login: "idp", name: "IdP test" },
      category: "access",
      action: "sso.test",
      target: `${id.toUpperCase()}: ${result.ok ? (result.email ?? result.subject ?? "ok") : (result.error ?? "failed")}`,
      result: result.ok ? "ok" : "bad",
      detail: { groups: result.groups ?? [] },
    });
  });
}

/** Whether members must sign in through the organization's SSO. */
export async function ssoRequired(db: Pick<Db, "select">): Promise<boolean> {
  const [row] = await db.select({ on: authPolicy.ssoRequired }).from(authPolicy).where(eq(authPolicy.id, 1));
  return row?.on ?? false;
}

/** Require SSO for every member but the admins (who keep a password, with TOTP), or lift it. Turning it on ends the
 * sessions of everyone else, so a password session made before does not outlive the rule. */
export async function setSsoRequired(db: Db, by: By, on: boolean): Promise<void> {
  await db.transaction(async (tx) => {
    if (on) {
      const [enabled] = await tx.select({ id: ssoConnections.id }).from(ssoConnections).where(eq(ssoConnections.enabled, true));
      if (!enabled) throw new AccessError(409, "turn on an SSO connection before requiring SSO");
    }
    await tx
      .insert(authPolicy)
      .values({ id: 1, ssoRequired: on, updatedBy: by.login, updatedAt: new Date() })
      .onConflictDoUpdate({ target: authPolicy.id, set: { ssoRequired: on, updatedBy: by.login, updatedAt: new Date() } });
    if (on) {
      const others = tx.select({ id: members.authUserId }).from(members).where(ne(members.workspaceRole, "admin"));
      await tx.delete(authSessions).where(inArray(authSessions.userId, sql`(${others})`));
    }
    await audit(tx, { actor: by, category: "access", action: "policy.sso", target: on ? "SSO required" : "SSO optional", result: "ok" });
  });
}

/** The connections as Better Auth's SSO plugin takes them. The OIDC entry asks for the `groups` claim along with the
 * profile; the SAML entry identifies the organization by its SP entity ID and trusts the certificate in the IdP's
 * metadata alone. */
export function toProviders(rows: Row[], key: Buffer, authBase: string): DefaultSSO[] {
  const urls = spUrls(authBase);
  const out: DefaultSSO[] = [];
  for (const r of rows) {
    if (r.id === "oidc" && r.issuer && r.clientId && r.clientSecretSealed) {
      let clientSecret: string;
      try {
        clientSecret = openSecret(key, secretPurpose("oidc"), r.clientSecretSealed);
      } catch {
        continue;
      }
      out.push({
        providerId: "oidc",
        domain: "",
        oidcConfig: {
          issuer: r.issuer,
          clientId: r.clientId,
          clientSecret,
          pkce: true,
          discoveryEndpoint: `${r.issuer}/.well-known/openid-configuration`,
          scopes: ["openid", "email", "profile"],
          mapping: { email: "email", name: "name", extraFields: { groups: "groups" } },
        },
      });
    }
    if (r.id === "saml" && r.idpMetadata) {
      out.push({
        providerId: "saml",
        domain: "",
        samlConfig: {
          issuer: urls.samlEntityId,
          entryPoint: "",
          callbackUrl: "/",
          idpMetadata: { metadata: r.idpMetadata },
          spMetadata: { entityID: urls.samlEntityId },
          audience: urls.samlEntityId,
          mapping: { email: "email", name: "displayName", firstName: "givenName", lastName: "surname" },
        },
      });
    }
  }
  return out;
}

/** The connections of one organization's Better Auth instance, read again before each SSO request: an admin's change
 * on one server reaches every server's instance at the next sign-in. */
export class SsoRegistry {
  /** Handed to the SSO plugin as its `defaultSSO`, and refilled in place. */
  readonly providers: DefaultSSO[] = [];
  private enabled = new Set<ConnectionId>();
  private issuerOrigins: string[] = [];

  constructor(
    private readonly load: () => Promise<Row[]>,
    private readonly key: Buffer,
    private readonly authBase: string,
  ) {}

  async refresh(): Promise<void> {
    const rows = await this.load();
    this.providers.splice(0, this.providers.length, ...toProviders(rows, this.key, this.authBase));
    this.enabled = new Set(rows.filter((r) => r.enabled).map((r) => r.id));
    this.issuerOrigins = rows.flatMap((r) => {
      if (r.id !== "oidc" || !r.issuer) return [];
      try {
        return [new URL(r.issuer).origin];
      } catch {
        return [];
      }
    });
  }

  isEnabled(id: string): boolean {
    return this.enabled.has(id as ConnectionId);
  }

  anyEnabled(): ConnectionId[] {
    return CONNECTION_IDS.filter((id) => this.enabled.has(id));
  }

  /** The OIDC issuer's origin, which the plugin must trust to fetch its discovery document and keys. */
  origins(): string[] {
    return this.issuerOrigins;
  }
}
