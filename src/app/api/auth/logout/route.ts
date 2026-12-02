import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { forgetHubSession } from "@/lib/auth/hub-session";
import { authFor } from "@/lib/auth/instance";
import { config } from "@/lib/config";
import { hubFetch } from "@/lib/hub";
import { sameOrigin } from "@/lib/same-origin";
import { currentSession, LEGACY_COOKIE } from "@/lib/session";
import { currentOrg } from "@/lib/tenant/request";

export async function POST(req: Request) {
  if (!sameOrigin(req)) return NextResponse.json({ error: "cross-origin write refused" }, { status: 403 });
  const session = await currentSession();
  if (session?.token) await hubFetch(config().hubUrl, session.token, "/v1/auth/logout", { method: "POST" }).catch(() => null);
  const res = NextResponse.json({ ok: true });
  try {
    const auth = authFor(await currentOrg());
    const signedIn = await auth.api.getSession({ headers: req.headers });
    if (signedIn) await forgetHubSession(db(), signedIn.session.id);
    const out = await auth.api.signOut({ headers: req.headers, returnHeaders: true });
    for (const cookie of out.headers.getSetCookie()) res.headers.append("Set-Cookie", cookie);
  } catch {
    // No session to end: the cookies below are cleared all the same.
  }
  res.cookies.delete(LEGACY_COOKIE);
  return res;
}
