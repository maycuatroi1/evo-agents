import { currentOrg } from "../tenant/request";
import type { Org } from "../tenant/context";
import { keyId, KeyError, masterKeysFrom, openBytes, parseKey, sealBytes, type MasterKeys } from "../tenant/keys";

// The connectors' keys at rest (and the drive imports' credentials): AES-256-GCM under the organization's data key
// (src/lib/tenant/keys.ts), which the control plane keeps wrapped under the platform's master key. The sealed box
// carries the id of the key that sealed it. A box sealed directly under a master key, as a deployment of one
// organization sealed it under CONNECTOR_MASTER_KEY, still opens while that master key is set, and is stale until it
// is sealed again under the organization's key. The connector's id is the additional data: a box copied onto another
// connector does not open. Nothing here logs, and no error names a value.

export interface SealedKey {
  /** base64url of iv (12) + tag (16) + ciphertext. */
  box: string;
  /** The first 16 hex digits of SHA-256 of the key that sealed it: which key, never the key itself. */
  masterId: string;
}

export class VaultError extends Error {}

export interface Vault {
  /** Whether a sealing key is set: without one, keys can be neither added nor opened. */
  ready: boolean;
  seal(connector: string, fields: Record<string, string>): SealedKey;
  open(connector: string, sealed: SealedKey): Record<string, string>;
  /** Whether the box was sealed under an older key and should be sealed again. */
  stale(sealed: SealedKey): boolean;
}

/** Where a worker or a request gets the vault of the organization it runs for. */
export type VaultOf = Vault | (() => Vault | Promise<Vault>);

export const vaultOf = (v: VaultOf): Vault | Promise<Vault> => (typeof v === "function" ? v() : v);

const aad = (connector: string) => `connector:${connector}`;

/** A vault that seals under `current` and opens what any of `keys` sealed. */
function keyVault(current: Buffer | null, keys: (Buffer | null)[], unset: string): Vault {
  const byId = new Map<string, Buffer>();
  for (const k of [current, ...keys]) if (k) byId.set(keyId(k), k);
  return {
    ready: current !== null,
    seal(connector, fields) {
      if (!current) throw new VaultError(unset);
      return { box: sealBytes(current, aad(connector), Buffer.from(JSON.stringify(fields), "utf8")), masterId: keyId(current) };
    },
    open(connector, sealed) {
      const key = byId.get(sealed.masterId);
      if (!key) throw new VaultError("the master key that sealed this connector's key is not set");
      const plain = openBytes(key, aad(connector), sealed.box);
      if (!plain) throw new VaultError("the connector's key does not open: it was sealed for another connector or altered");
      return JSON.parse(plain.toString("utf8")) as Record<string, string>;
    },
    stale(sealed) {
      return current !== null && sealed.masterId !== keyId(current);
    },
  };
}

/** A vault under the master keys of a deployment of one organization (CONNECTOR_MASTER_KEY, and
 * CONNECTOR_MASTER_KEY_PREVIOUS during a rotation): what such a deployment sealed, read when it becomes an
 * organization of the platform. */
export function vaultFrom(env: Record<string, string | undefined> = process.env): Vault {
  const parse = (name: string) => {
    const raw = env[name];
    if (!raw) return null;
    try {
      return parseKey(raw, "CONNECTOR_MASTER_KEY");
    } catch (e) {
      throw new VaultError(e instanceof KeyError ? e.message : "CONNECTOR_MASTER_KEY must be 32 bytes, in hex or base64");
    }
  };
  return keyVault(parse("CONNECTOR_MASTER_KEY"), [parse("CONNECTOR_MASTER_KEY_PREVIOUS")], "CONNECTOR_MASTER_KEY is not set: no key can be stored");
}

/** The organization's vault: it seals under the organization's data key, and still opens a box sealed under one of the
 * platform's master keys before the organization had a key of its own. */
export function orgVault(org: Pick<Org, "dataKey">, master: MasterKeys = masterKeysFrom()): Vault {
  return keyVault(org.dataKey ?? null, [master.current, master.previous], "this organization has no key yet: no key can be stored");
}

/** The vault of the organization this code runs for. */
export async function currentVault(): Promise<Vault> {
  return orgVault(await currentOrg());
}
