import { createHmac, timingSafeEqual } from "node:crypto";

/** `sha256=` and the hex HMAC-SHA256 of the timestamp, a dot and the raw body: the hub's signing rule both ways. */
export function sign(secret: string, timestamp: string, body: string | Buffer): string {
  const mac = createHmac("sha256", secret).update(timestamp).update(".").update(body).digest("hex");
  return `sha256=${mac}`;
}

export function verify(
  secret: string,
  timestamp: string | null,
  body: string | Buffer,
  header: string | null,
  now: number = Date.now() / 1000,
  windowSeconds = 300,
): boolean {
  if (!timestamp || !header || !/^\d{1,12}$/.test(timestamp)) return false;
  if (Math.abs(now - Number(timestamp)) > windowSeconds) return false;
  const expected = Buffer.from(sign(secret, timestamp, body));
  const given = Buffer.from(header);
  return expected.length === given.length && timingSafeEqual(expected, given);
}
