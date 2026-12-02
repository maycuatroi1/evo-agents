import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { isDeactivated } from "./access/store";
import { config } from "./config";
import { seal, unseal } from "./seal";
import { currentOrgSlug } from "./tenant/request";

export const COOKIE = "ws_session";

export interface Session {
  /** The organization the session was made on: it is good on that organization's host only. */
  org: string;
  token: string;
  login: string;
  /** Shown in the app; the login when the sign-in gave no name (and in sessions sealed before names). */
  name?: string;
  admin: boolean;
  expiresAt: string;
}

/** A redirect sent as given, a path of the app or an absolute URL: req.url names the address the server binds
 * (0.0.0.0:3000 in the image, or the host behind a proxy), not the one the browser used, so nothing is resolved
 * against it. */
export function redirectTo(location: string): NextResponse {
  return new NextResponse(null, { status: 307, headers: { Location: location } });
}

export function packSession(secret: string, session: Session): string {
  return seal(secret, session);
}

/** The session a cookie holds, when it is sealed with `secret`, has not expired and was made on `org`: a session of
 * one organization brought to another's host is refused, even if copied there by hand. */
export function readSession(secret: string, cookie: string | undefined, org: string, now = Date.now()): Session | null {
  if (!cookie) return null;
  const session = unseal<Session>(secret, cookie);
  if (!session || session.org !== org || Date.parse(session.expiresAt) <= now) return null;
  return session;
}

/** The signed-in person, or null: on the root domain, with no cookie, an expired one, one of another organization,
 * or a person an admin deactivated since they signed in (deactivation stops every route at once, not at the cookie's
 * expiry). */
export async function currentSession(): Promise<Session | null> {
  const org = await currentOrgSlug();
  if (!org) return null;
  const jar = await cookies();
  const session = readSession(config().sessionKey, jar.get(COOKIE)?.value, org);
  if (!session) return null;
  return (await isDeactivated(db(), session.login)) ? null : session;
}

/** The session cookie's attributes. No Domain: the cookie is the host's alone, so the browser never sends one
 * organization's cookie to another's subdomain. */
export function cookieOptions(expiresAt: string) {
  return {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax" as const,
    path: "/",
    expires: new Date(expiresAt),
  };
}
