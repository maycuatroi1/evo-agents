import { eq, sql } from "drizzle-orm";
import type { ControlDb } from "@/db/control/client";
import { orgs, platformKeys } from "@/db/control/schema";
import type { Approval } from "../connectors/governance";
import { KeyError, keyId, masterById, openBytes, sealBytes, type MasterKeys } from "../tenant/keys";

// The platform's own keys to the model providers, so an organization without a key of its own still makes real
// images, videos, voices and music. One key per provider reaches every connector of that provider; each is sealed in
// the control plane under the platform's master key, opened only in the server's memory for one call, and never sent
// to a browser, written to a log, or copied into an organization's database. The platform admin turns them on or off
// for each organization and sets what they may spend there in a month; the calls made with them go into the
// organization's call log with the source "platform", which is what the cap counts.

export const PLATFORM_PROVIDERS = {
  google: { name: "Google", secret: "gemini-api-key", connectors: ["imagen", "veo", "geminitts", "lyria"] },
  openai: { name: "OpenAI", secret: "openai-api-key", connectors: ["gptimage"] },
  elevenlabs: { name: "ElevenLabs", secret: "elevenlabs-api-key", connectors: ["elevenlabs"] },
  kling: { name: "Kling", secret: "kling-api-key", connectors: ["kling"] },
} as const satisfies Record<string, { name: string; secret: string; connectors: readonly string[] }>;

export type PlatformProvider = keyof typeof PLATFORM_PROVIDERS;
export const PLATFORM_PROVIDER_IDS = Object.keys(PLATFORM_PROVIDERS) as PlatformProvider[];

/** The monthly cap of an organization's calls with the platform's keys, until the platform admin sets another. */
export const DEFAULT_PLATFORM_CAP_USD = 50;

export function providerOfConnector(connector: string): PlatformProvider | null {
  return PLATFORM_PROVIDER_IDS.find((p) => (PLATFORM_PROVIDERS[p].connectors as readonly string[]).includes(connector)) ?? null;
}

export const isPlatformProvider = (p: string): p is PlatformProvider => (PLATFORM_PROVIDER_IDS as string[]).includes(p);

/** The credential fields of a provider's key as it is given: Kling's access and secret key as JSON or
 * `access:secret`, every other provider's single API key. */
export function fieldsOf(provider: PlatformProvider, raw: string): Record<string, string> {
  const value = raw.trim();
  if (!value) throw new KeyError(`the ${PLATFORM_PROVIDERS[provider].name} key is empty`);
  if (provider !== "kling") return { apiKey: value };
  if (value.startsWith("{")) {
    let parsed: unknown;
    try {
      parsed = JSON.parse(value);
    } catch {
      throw new KeyError("the Kling key is not JSON with accessKey and secretKey");
    }
    const o = parsed as { accessKey?: unknown; secretKey?: unknown };
    if (typeof o.accessKey === "string" && o.accessKey && typeof o.secretKey === "string" && o.secretKey) return { accessKey: o.accessKey, secretKey: o.secretKey };
    throw new KeyError("the Kling key is not JSON with accessKey and secretKey");
  }
  const at = value.indexOf(":");
  if (at <= 0 || at === value.length - 1) throw new KeyError("the Kling key is accessKey:secretKey");
  return { accessKey: value.slice(0, at), secretKey: value.slice(at + 1) };
}

const aad = (provider: string) => `platform-key:${provider}`;

export function sealProviderKey(master: MasterKeys, provider: PlatformProvider, fields: Record<string, string>): string {
  if (!master.current) throw new KeyError("PLATFORM_MASTER_KEY is not set: no platform key can be stored");
  return `${keyId(master.current)}.${sealBytes(master.current, aad(provider), Buffer.from(JSON.stringify(fields), "utf8"))}`;
}

/** The fields a sealed provider key holds, or null when the master key that sealed it is not set, or the box was
 * moved to another provider or altered. */
export function openProviderKey(master: MasterKeys, provider: string, sealed: string): Record<string, string> | null {
  const at = sealed.indexOf(".");
  const key = at > 0 ? masterById(master, sealed.slice(0, at)) : null;
  if (!key) return null;
  const plain = openBytes(key, aad(provider), sealed.slice(at + 1));
  return plain ? (JSON.parse(plain.toString("utf8")) as Record<string, string>) : null;
}

export interface ProviderKeyListing {
  provider: PlatformProvider;
  name: string;
  secret: string;
  connectors: readonly string[];
  present: boolean;
  approvedBy: string | null;
  addedAt: string | null;
  rotatedAt: string | null;
}

/** The platform's keys for the console: which providers have one and since when, never a value. */
export async function listProviderKeys(control: ControlDb): Promise<ProviderKeyListing[]> {
  const rows = await control.select({ provider: platformKeys.provider, approvedBy: platformKeys.approvedBy, addedAt: platformKeys.addedAt, rotatedAt: platformKeys.rotatedAt }).from(platformKeys);
  return PLATFORM_PROVIDER_IDS.map((p) => {
    const row = rows.find((r) => r.provider === p);
    const { name, secret, connectors } = PLATFORM_PROVIDERS[p];
    return { provider: p, name, secret, connectors, present: !!row, approvedBy: row?.approvedBy ?? null, addedAt: row?.addedAt.toISOString() ?? null, rotatedAt: row?.rotatedAt?.toISOString() ?? null };
  });
}

/** Store the platform's key of a provider, or replace it; `by` is the platform admin whose approval it carries. */
export async function putProviderKey(control: ControlDb, master: MasterKeys, provider: PlatformProvider, raw: string, by: string): Promise<{ replaced: boolean }> {
  const sealedKey = sealProviderKey(master, provider, fieldsOf(provider, raw));
  const [had] = await control.select({ p: platformKeys.provider }).from(platformKeys).where(eq(platformKeys.provider, provider));
  await control
    .insert(platformKeys)
    .values({ provider, sealedKey, approvedBy: by })
    .onConflictDoUpdate({ target: platformKeys.provider, set: { sealedKey, approvedBy: by, rotatedAt: sql`now()` } });
  forgetProviderKeys();
  return { replaced: !!had };
}

export async function deleteProviderKey(control: ControlDb, provider: PlatformProvider): Promise<boolean> {
  const gone = await control.delete(platformKeys).where(eq(platformKeys.provider, provider)).returning({ p: platformKeys.provider });
  forgetProviderKeys();
  return gone.length > 0;
}

export interface OrgPlatformKeys {
  on: boolean;
  capUsd: number;
}

export async function setOrgPlatformKeys(control: ControlDb, slug: string, change: Partial<OrgPlatformKeys>): Promise<OrgPlatformKeys | null> {
  const set: Partial<typeof orgs.$inferInsert> = {};
  if (change.on !== undefined) set.platformKeysOn = change.on;
  if (change.capUsd !== undefined) {
    if (!Number.isFinite(change.capUsd) || change.capUsd < 0 || change.capUsd > 1_000_000) throw new KeyError("the cap is a number of USD from 0");
    set.platformCapUsd = change.capUsd;
  }
  const [row] = await control
    .update(orgs)
    .set({ ...set, updatedAt: sql`now()` })
    .where(eq(orgs.slug, slug))
    .returning({ on: orgs.platformKeysOn, capUsd: orgs.platformCapUsd });
  return row ?? null;
}

/** A platform key a connector may call with: its credential and the platform's approval. */
export interface ProviderGrant {
  fields: Record<string, string>;
  approval: Approval;
}

/** What the connector store asks of the platform for the organization it runs for. */
export interface PlatformKeySource {
  /** The organization's switch and cap; null when it has none (a private installation). */
  settings(): Promise<OrgPlatformKeys | null>;
  /** The platform's key that reaches `connector`, if the platform holds one. */
  key(connector: string): Promise<ProviderGrant | null>;
}

/** The platform's keys as read from the control plane, kept `ttlMs` so a call does not read it each time. */
export function controlKeyring(control: () => ControlDb, master: () => MasterKeys, ttlMs = 30_000, now: () => number = Date.now): (connector: string) => Promise<ProviderGrant | null> {
  return async (connector) => {
    const provider = providerOfConnector(connector);
    if (!provider) return null;
    if (!cache.rows || now() - cache.at >= ttlMs) {
      const rows = Promise.resolve(control().select().from(platformKeys));
      cache.rows = rows;
      cache.at = now();
      rows.catch(() => {
        if (cache.rows === rows) cache.rows = null;
      });
    }
    const row = (await cache.rows).find((r) => r.provider === provider);
    if (!row) return null;
    const fields = openProviderKey(master(), provider, row.sealedKey);
    return fields ? { fields, approval: { by: `platform (${row.approvedBy})`, at: (row.rotatedAt ?? row.addedAt).toISOString() } } : null;
  };
}

const cache: { at: number; rows: Promise<(typeof platformKeys.$inferSelect)[]> | null } = { at: 0, rows: null };

/** Drop the keyring's cache: a key just stored or deleted counts at once on this replica. */
export function forgetProviderKeys(): void {
  cache.rows = null;
}

/** The platform's keys for the organization the code runs for, read from the control plane (CONTROL_DATABASE_URL);
 * none in a deployment without one. */
export function platformKeySource(env: Record<string, string | undefined> = process.env): PlatformKeySource {
  const on = !!env.CONTROL_DATABASE_URL;
  let keyring: ((connector: string) => Promise<ProviderGrant | null>) | null = null;
  return {
    async settings() {
      if (!on) return null;
      const { currentOrg } = await import("../tenant/request");
      const { NoOrgContextError } = await import("../tenant/context");
      try {
        return (await currentOrg()).platformKeys ?? null;
      } catch (e) {
        if (e instanceof NoOrgContextError) return null;
        throw e;
      }
    },
    async key(connector) {
      if (!on || !providerOfConnector(connector)) return null;
      if (!keyring) {
        const { controlDb } = await import("@/db/control/client");
        const { masterKeysFrom } = await import("../tenant/keys");
        keyring = controlKeyring(() => controlDb(env.CONTROL_DATABASE_URL), () => masterKeysFrom(env));
      }
      return keyring(connector);
    },
  };
}
