import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { isDeactivated } from "./access/store";
import { config } from "./config";
import { seal, unseal } from "./seal";

export const COOKIE = "ws_session";

export interface Session {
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

export function readSession(secret: string, cookie: string | undefined, now = Date.now()): Session | null {
  if (!cookie) return null;
  const session = unseal<Session>(secret, cookie);
  if (!session || Date.parse(session.expiresAt) <= now) return null;
  return session;
}

/** The signed-in person, or null: no cookie, an expired one, or a person an admin deactivated since they signed in
 * (deactivation stops every route at once, not at the cookie's expiry). */
export async function currentSession(): Promise<Session | null> {
  const jar = await cookies();
  const session = readSession(config().sessionKey, jar.get(COOKIE)?.value);
  if (!session) return null;
  return (await isDeactivated(db(), session.login)) ? null : session;
}

export function cookieOptions(expiresAt: string) {
  return {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax" as const,
    path: "/",
    expires: new Date(expiresAt),
  };
}
