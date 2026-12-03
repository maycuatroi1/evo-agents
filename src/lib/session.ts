import { cache } from "react";
import { headers } from "next/headers";
import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { authFor } from "./auth/instance";
import { resolveSignIn, type Resolved, type Session } from "./auth/resolve";
import { config } from "./config";
import { NoOrgContextError } from "./tenant/context";
import { currentOrg, currentOrgSlug } from "./tenant/request";

// The signed-in person. Sign-in runs on the organization's Better Auth instance (src/lib/auth): its session cookie is
// the host's alone (no Domain attribute) and signed under the organization's own secret, so a cookie of one
// organization means nothing on another's host. The hub token behind it stays sealed in the organization's database.

export type { Session } from "./auth/resolve";

/** The cookie of the sign-in before Better Auth: still cleared on sign-out, never read. */
export const LEGACY_COOKIE = "ws_session";

/** A redirect sent as given, a path of the app or an absolute URL: req.url names the address the server binds
 * (0.0.0.0:3000 in the image, or the host behind a proxy), not the one the browser used, so nothing is resolved
 * against it. */
export function redirectTo(location: string): NextResponse {
  return new NextResponse(null, { status: 307, headers: { Location: location } });
}

/** The sign-in as the request's cookies show it: the app's session, a member who must set up MFA first, or null (on the
 * root domain, with no cookie or an expired one, one of another organization, or a member deactivated since). */
export const resolveSession = cache(async (): Promise<Resolved | null> => {
  const slug = await currentOrgSlug();
  if (!slug) return null;
  try {
    const org = await currentOrg();
    const signedIn = await authFor(org).api.getSession({ headers: await headers() });
    if (!signedIn) return null;
    const cfg = config();
    return await resolveSignIn(db(), org, signedIn, { hubUrl: cfg.hubUrl, sessionKey: cfg.sessionKey });
  } catch (e) {
    if (e instanceof NoOrgContextError) return null;
    throw e;
  }
});

/** The signed-in person with the workspace open to them, or null. */
export async function currentSession(): Promise<Session | null> {
  const r = await resolveSession();
  return r?.kind === "ok" ? r.session : null;
}
