import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";

// TOTP (RFC 6238: HMAC-SHA1, 30-second steps, 6 digits) for the platform admins' sign-in on the console. The
// organizations' members use Better Auth's own two-factor plugin; the console has no Better Auth instance, since it
// signs in against the control plane.

const ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
export const STEP_SECONDS = 30;
const DIGITS = 6;

export function base32Encode(buf: Buffer): string {
  let bits = 0;
  let value = 0;
  let out = "";
  for (const byte of buf) {
    value = (value << 8) | byte;
    bits += 8;
    while (bits >= 5) {
      out += ALPHABET[(value >>> (bits - 5)) & 31];
      bits -= 5;
    }
  }
  if (bits > 0) out += ALPHABET[(value << (5 - bits)) & 31];
  return out;
}

export function base32Decode(text: string): Buffer {
  const clean = text.toUpperCase().replace(/=+$/, "").replace(/\s+/g, "");
  let bits = 0;
  let value = 0;
  const out: number[] = [];
  for (const ch of clean) {
    const i = ALPHABET.indexOf(ch);
    if (i < 0) throw new Error("not base32");
    value = (value << 5) | i;
    bits += 5;
    if (bits >= 8) {
      out.push((value >>> (bits - 8)) & 255);
      bits -= 8;
    }
  }
  return Buffer.from(out);
}

/** A new secret: 20 random bytes, in base32 as authenticator apps take it. */
export const newTotpSecret = () => base32Encode(randomBytes(20));

/** The time step of `ms`. */
export const stepOf = (ms: number) => Math.floor(ms / 1000 / STEP_SECONDS);

/** The code of `secret` at time step `step`. */
export function totpAt(secret: string, step: number): string {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(step));
  const mac = createHmac("sha1", base32Decode(secret)).update(counter).digest();
  const offset = mac[mac.length - 1]! & 15;
  const bin = (mac.readUInt32BE(offset) & 0x7fffffff) % 10 ** DIGITS;
  return String(bin).padStart(DIGITS, "0");
}

/** The time step `code` belongs to, within one step either side of `now`, or null. */
export function matchTotp(secret: string, code: string, now: number): number | null {
  const given = Buffer.from(code.replace(/\s+/g, ""));
  if (given.length !== DIGITS) return null;
  const at = stepOf(now);
  for (const step of [at - 1, at, at + 1]) {
    const want = Buffer.from(totpAt(secret, step));
    if (timingSafeEqual(want, given)) return step;
  }
  return null;
}

/** The otpauth:// address an authenticator app reads (as a QR code or pasted). */
export function otpauthUri(secret: string, account: string, issuer = "Creative Workspace platform"): string {
  const label = encodeURIComponent(`${issuer}:${account}`);
  return `otpauth://totp/${label}?secret=${secret}&issuer=${encodeURIComponent(issuer)}&algorithm=SHA1&digits=${DIGITS}&period=${STEP_SECONDS}`;
}
