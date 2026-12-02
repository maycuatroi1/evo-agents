import { NextResponse } from "next/server";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad, body } from "@/lib/access/http";
import { authFor } from "@/lib/auth/instance";
import { isConnectionId } from "@/lib/auth/sso-connections";
import { currentOrg } from "@/lib/tenant/request";

// A test sign-in through a connection that is still off: the admin's browser goes to the IdP and back, the resolver
// keeps what came back (subject, address, groups) on the connection, and no session is made. The Access screen then
// shows the result, and the connection may be turned on.
export async function POST(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const b = await body(req);
  if (!isConnectionId(b?.id)) return bad("id must be oidc or saml");
  const auth = authFor(await currentOrg());
  try {
    const started = await auth.api.signInSSO({
      body: { providerId: b.id, callbackURL: "/access?sso_test=1", errorCallbackURL: "/access?sso_test=1" },
      headers: req.headers,
      returnHeaders: true,
    });
    const res = NextResponse.json({ url: started.response.url });
    for (const cookie of started.headers.getSetCookie()) res.headers.append("Set-Cookie", cookie);
    return res;
  } catch {
    return bad("this connection could not start a sign-in: check its settings", 409);
  }
}
