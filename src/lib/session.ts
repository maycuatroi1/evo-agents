import { cookies } from "next/headers";
import { config } from "./config";
import { seal, unseal } from "./seal";

export const COOKIE = "ws_session";

export interface Session {
  token: string;
  login: string;
  admin: boolean;
  expiresAt: string;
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

export async function currentSession(): Promise<Session | null> {
  const jar = await cookies();
  return readSession(config().sessionKey, jar.get(COOKIE)?.value);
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
