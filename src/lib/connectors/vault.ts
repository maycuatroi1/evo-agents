import { createCipheriv, createDecipheriv, createHash, randomBytes } from "node:crypto";

// The connectors' keys at rest: AES-256-GCM under the master key CONNECTOR_MASTER_KEY (32 bytes, base64 or hex), which
// only the environment holds. The sealed box carries its master key's id, so a rotated master key opens the old rows
// with CONNECTOR_MASTER_KEY_PREVIOUS until they are sealed again. The connector's id is the additional data: a box
// copied onto another connector does not open. Nothing here logs, and no error names a value.

export interface SealedKey {
  /** base64url of iv (12) + tag (16) + ciphertext. */
  box: string;
  /** The first 16 hex digits of SHA-256 of the master key: which master key sealed it, never the key itself. */
  masterId: string;
}

export class VaultError extends Error {}

function parseKey(raw: string): Buffer {
  const value = raw.trim();
  const key = /^[0-9a-f]{64}$/i.test(value) ? Buffer.from(value, "hex") : Buffer.from(value, "base64");
  if (key.length !== 32) throw new VaultError("CONNECTOR_MASTER_KEY must be 32 bytes, in hex or base64");
  return key;
}

const idOf = (key: Buffer) => createHash("sha256").update(key).digest("hex").slice(0, 16);

export interface Vault {
  /** Whether a master key is set: without one, keys can be neither added nor opened. */
  ready: boolean;
  seal(connector: string, fields: Record<string, string>): SealedKey;
  open(connector: string, sealed: SealedKey): Record<string, string>;
  /** Whether the box was sealed under an older master key and should be sealed again. */
  stale(sealed: SealedKey): boolean;
}

export function vaultFrom(env: Record<string, string | undefined> = process.env): Vault {
  const current = env.CONNECTOR_MASTER_KEY ? parseKey(env.CONNECTOR_MASTER_KEY) : null;
  const previous = env.CONNECTOR_MASTER_KEY_PREVIOUS ? parseKey(env.CONNECTOR_MASTER_KEY_PREVIOUS) : null;
  const keys = new Map<string, Buffer>();
  for (const k of [current, previous]) if (k) keys.set(idOf(k), k);
  return {
    ready: current !== null,
    seal(connector, fields) {
      if (!current) throw new VaultError("CONNECTOR_MASTER_KEY is not set: no key can be stored");
      const iv = randomBytes(12);
      const cipher = createCipheriv("aes-256-gcm", current, iv);
      cipher.setAAD(Buffer.from(`connector:${connector}`));
      const body = Buffer.concat([cipher.update(JSON.stringify(fields), "utf8"), cipher.final()]);
      return { box: Buffer.concat([iv, cipher.getAuthTag(), body]).toString("base64url"), masterId: idOf(current) };
    },
    open(connector, sealed) {
      const key = keys.get(sealed.masterId);
      if (!key) throw new VaultError("the master key that sealed this connector's key is not set");
      try {
        const raw = Buffer.from(sealed.box, "base64url");
        const decipher = createDecipheriv("aes-256-gcm", key, raw.subarray(0, 12));
        decipher.setAAD(Buffer.from(`connector:${connector}`));
        decipher.setAuthTag(raw.subarray(12, 28));
        const plain = Buffer.concat([decipher.update(raw.subarray(28)), decipher.final()]);
        return JSON.parse(plain.toString("utf8")) as Record<string, string>;
      } catch {
        throw new VaultError("the connector's key does not open: it was sealed for another connector or altered");
      }
    },
    stale(sealed) {
      return current !== null && sealed.masterId !== idOf(current);
    },
  };
}
