import { NextResponse } from "next/server";
import { controlDb } from "@/db/control/client";
import { config } from "../config";
import { sameOrigin } from "../same-origin";
import { ORG_HEADER, singleOrgOf } from "../tenant/host";
import { masterKeysFrom } from "../tenant/keys";
import { PLATFORM_COOKIE, platformAdminOf } from "./admins";

// What the root domain's API routes share: they answer on the root domain alone (the middleware gives them a 404 on a
// subdomain; ORG_HEADER is checked here as well), a write must come from a page of the root domain, and the console's
// routes want a platform admin's session. A private installation (WORKSPACE_SINGLE_ORG) has none of them.

const refuse = (error: string, status: number) => NextResponse.json({ error }, { status });

/** The refusal of a request that is not the root domain's, or of a write from elsewhere; null when it may go on. */
export function rootOnly(req: Request, opts: { write?: boolean } = {}): NextResponse | null {
  if (req.headers.get(ORG_HEADER) || singleOrgOf()) return refuse("not found", 404);
  if (opts.write && !sameOrigin(req)) return refuse("cross-origin request refused", 403);
  return null;
}

/** The root domain as a browser reaches it, e.g. https://example.com. */
export function rootUrl(): string {
  const cfg = config();
  const scheme = cfg.publicScheme ?? (process.env.NODE_ENV === "production" ? "https" : "http");
  return `${scheme}://${cfg.rootDomain}${cfg.publicPort ? `:${cfg.publicPort}` : ""}`;
}

export const platformControl = () => ({ control: controlDb(), master: masterKeysFrom() });

/** The session cookie's value in a request. */
export function cookieOf(req: Request, name: string): string | undefined {
  for (const part of (req.headers.get("cookie") ?? "").split(";")) {
    const at = part.indexOf("=");
    if (at > 0 && part.slice(0, at).trim() === name) return decodeURIComponent(part.slice(at + 1).trim());
  }
  return undefined;
}

/** The platform admin the request is signed in as, or the refusal. */
export async function guardPlatform(req: Request, opts: { write?: boolean } = {}): Promise<{ ok: true; admin: { id: string; email: string } } | { ok: false; response: NextResponse }> {
  const refused = rootOnly(req, opts);
  if (refused) return { ok: false, response: refused };
  const admin = await platformAdminOf(controlDb(), cookieOf(req, PLATFORM_COOKIE));
  if (!admin) return { ok: false, response: refuse("not signed in", 401) };
  return { ok: true, admin };
}

/** The console's session cookie: the root domain's alone (no Domain attribute, so no subdomain gets it). */
export function sessionCookie(token: string, expiresAt: Date | null) {
  return {
    name: PLATFORM_COOKIE,
    value: token,
    httpOnly: true,
    sameSite: "strict" as const,
    secure: (config().publicScheme ?? (process.env.NODE_ENV === "production" ? "https" : "http")) === "https",
    path: "/",
    ...(expiresAt ? { expires: expiresAt } : { maxAge: 0 }),
  };
}
