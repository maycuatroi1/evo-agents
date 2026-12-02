import { NextResponse } from "next/server";
import { PlatformAuthError, signInPlatform } from "@/lib/platform/admins";
import { platformControl, rootOnly, sessionCookie } from "@/lib/platform/http";
import { clientIp } from "@/lib/platform/rate-limit";

// The console's sign-in (root domain only): address, password and TOTP code.
export async function POST(req: Request) {
  const refused = rootOnly(req, { write: true });
  if (refused) return refused;
  const b = (await req.json().catch(() => null)) as Record<string, unknown> | null;
  const str = (k: string) => (typeof b?.[k] === "string" ? (b[k] as string) : "");
  try {
    const { token, expiresAt } = await signInPlatform(platformControl(), { email: str("email"), password: str("password"), code: str("code") }, clientIp(req));
    const res = NextResponse.json({ ok: true });
    res.cookies.set(sessionCookie(token, expiresAt));
    return res;
  } catch (e) {
    if (e instanceof PlatformAuthError) return NextResponse.json({ error: e.message }, { status: e.status });
    throw e;
  }
}
