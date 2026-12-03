import { createCipheriv, createDecipheriv, createHash, randomBytes } from "node:crypto";

// The keys that seal an organization's secrets. Each organization has its own data key (32 random bytes): its hub app
// and webhook secrets, its database role's password, its bucket's secret key, its connectors' keys and its SSO client
// secret are sealed under it with AES-256-GCM. The data key itself is kept in the control plane wrapped under the
// platform's master key (PLATFORM_MASTER_KEY, 32 bytes in hex or base64), which only the environment holds. Rotating
// the master key rewraps the data keys alone: set the new key, move the old one to PLATFORM_MASTER_KEY_PREVIOUS and
// run `pnpm org:rekey`. Every box names the key that sealed it by id (the first 16 hex digits of its SHA-256), never
// the key, and carries what it is for as additional data, so a box moved to another organization or another field
// does not open. Nothing here logs, and no error names a value.

export class KeyError extends Error {}

export const keyId = (key: Buffer) => createHash("sha256").update(key).digest("hex").slice(0, 16);

export function parseKey(raw: string, name: string): Buffer {
  const value = raw.trim();
  const key = /^[0-9a-f]{64}$/i.test(value) ? Buffer.from(value, "hex") : Buffer.from(value, "base64");
  if (key.length !== 32) throw new KeyError(`${name} must be 32 bytes, in hex or base64`);
  return key;
}

/** AES-256-GCM of `plain` under `key` with `aad`: base64url of iv (12) + tag (16) + ciphertext. */
export function sealBytes(key: Buffer, aad: string, plain: Buffer): string {
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", key, iv);
  cipher.setAAD(Buffer.from(aad));
  const body = Buffer.concat([cipher.update(plain), cipher.final()]);
  return Buffer.concat([iv, cipher.getAuthTag(), body]).toString("base64url");
}

/** The bytes sealBytes sealed, or null when the box does not open under this key and additional data. */
export function openBytes(key: Buffer, aad: string, box: string): Buffer | null {
  try {
    const raw = Buffer.from(box, "base64url");
    if (raw.length < 28) return null;
    const decipher = createDecipheriv("aes-256-gcm", key, raw.subarray(0, 12));
    decipher.setAAD(Buffer.from(aad));
    decipher.setAuthTag(raw.subarray(12, 28));
    return Buffer.concat([decipher.update(raw.subarray(28)), decipher.final()]);
  } catch {
    return null;
  }
}

/** The platform's master keys: the current one seals, the current and the previous one open. */
export interface MasterKeys {
  current: Buffer | null;
  previous: Buffer | null;
}

/** PLATFORM_MASTER_KEY and PLATFORM_MASTER_KEY_PREVIOUS. CONNECTOR_MASTER_KEY, the master key of a deployment of one
 * organization, stands in for an unset PLATFORM_MASTER_KEY, so such a deployment keeps its key. */
export function masterKeysFrom(env: Record<string, string | undefined> = process.env): MasterKeys {
  const current = env.PLATFORM_MASTER_KEY || env.CONNECTOR_MASTER_KEY;
  const previous = env.PLATFORM_MASTER_KEY_PREVIOUS || (env.PLATFORM_MASTER_KEY ? undefined : env.CONNECTOR_MASTER_KEY_PREVIOUS);
  return {
    current: current ? parseKey(current, "PLATFORM_MASTER_KEY") : null,
    previous: previous ? parseKey(previous, "PLATFORM_MASTER_KEY_PREVIOUS") : null,
  };
}

/** The master key with this id, if it is set. */
export function masterById(master: MasterKeys, id: string): Buffer | null {
  for (const k of [master.current, master.previous]) if (k && keyId(k) === id) return k;
  return null;
}

const dataKeyAad = (orgId: string) => `org-data-key:${orgId}`;

/** A sealed value, as the control plane stores it: `<id of the key that sealed it>.<box>`. */
const pack = (id: string, box: string) => `${id}.${box}`;
function unpack(sealed: string): { id: string; box: string } | null {
  const at = sealed.indexOf(".");
  return at > 0 ? { id: sealed.slice(0, at), box: sealed.slice(at + 1) } : null;
}

/** A new data key for an organization, and the same key wrapped under the current master key. */
export function newDataKey(master: MasterKeys, orgId: string): { key: Buffer; wrapped: string } {
  if (!master.current) throw new KeyError("PLATFORM_MASTER_KEY is not set: no organization key can be made");
  const key = randomBytes(32);
  return { key, wrapped: wrapDataKey(master, orgId, key) };
}

export function wrapDataKey(master: MasterKeys, orgId: string, key: Buffer): string {
  if (!master.current) throw new KeyError("PLATFORM_MASTER_KEY is not set: no organization key can be made");
  return pack(keyId(master.current), sealBytes(master.current, dataKeyAad(orgId), key));
}

/** The organization's data key, unwrapped with whichever master key wrapped it. */
export function unwrapDataKey(master: MasterKeys, orgId: string, wrapped: string): Buffer {
  const p = unpack(wrapped);
  const mk = p ? masterById(master, p.id) : null;
  if (!p || !mk) throw new KeyError("the master key that wrapped this organization's key is not set");
  const key = openBytes(mk, dataKeyAad(orgId), p.box);
  if (!key || key.length !== 32) throw new KeyError("this organization's key does not open: it was wrapped for another organization or altered");
  return key;
}

/** Whether the data key was wrapped under an older master key and should be wrapped again. */
export function dataKeyStale(master: MasterKeys, wrapped: string): boolean {
  return master.current !== null && unpack(wrapped)?.id !== keyId(master.current);
}

/** Seal a secret of an organization under its data key. `purpose` names the field ("hub-app-secret",
 * "database-url", "sso-client-secret:<connection>"...): a box opens only for the purpose it was sealed for. */
export function sealSecret(dataKey: Buffer, purpose: string, value: string): string {
  return pack(keyId(dataKey), sealBytes(dataKey, purpose, Buffer.from(value, "utf8")));
}

/** A secret sealSecret sealed; a KeyError when it was sealed under another organization's key, for another purpose,
 * or altered. */
export function openSecret(dataKey: Buffer, purpose: string, sealed: string): string {
  const p = unpack(sealed);
  if (!p || p.id !== keyId(dataKey)) throw new KeyError(`the ${purpose} was sealed under another key`);
  const plain = openBytes(dataKey, purpose, p.box);
  if (!plain) throw new KeyError(`the ${purpose} does not open: it was sealed for another purpose or altered`);
  return plain.toString("utf8");
}

/** A secret, or null when none is stored. */
export const openOptional = (dataKey: Buffer, purpose: string, sealed: string | null | undefined): string | null =>
  sealed ? openSecret(dataKey, purpose, sealed) : null;

/** A random secret of `bytes` bytes, as base64url. */
export const randomSecret = (bytes = 32) => randomBytes(bytes).toString("base64url");
