import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { bad, body, refused } from "@/lib/access/http";
import { authFor } from "@/lib/auth/instance";
import { acceptInvite } from "@/lib/auth/invites";
import { config } from "@/lib/config";
import { sameOrigin } from "@/lib/same-origin";
import { currentOrg } from "@/lib/tenant/request";

// Accept an invitation with a password, on the organization's subdomain the link points to: the account is made with
// the invited address and role, then signed in as a password sign-in would be (an admin is then asked to set up TOTP
// when the organization's policy says so).
export async function POST(req: Request) {
  if (!sameOrigin(req)) return bad("cross-origin write refused", 403);
  const b = await body(req);
  const token = typeof b?.token === "string" ? b.token : "";
  const password = typeof b?.password === "string" ? b.password : "";
  const name = typeof b?.name === "string" ? b.name : undefined;
  if (!token || !password) return bad("token and password are required");
  const org = await currentOrg();
  const auth = authFor(org);
  let email: string;
  try {
    ({ email } = await acceptInvite(db(), org, auth, config().sessionKey, token, { name, password }));
  } catch (e) {
    if (e && typeof e === "object" && "statusCode" in e) return bad("this password is not accepted: use 10 to 128 characters", 400);
    return refused(e);
  }
  try {
    const signed = await auth.api.signInEmail({ body: { email, password }, headers: req.headers, returnHeaders: true });
    const res = NextResponse.json({ ok: true, twoFactor: "twoFactorRedirect" in signed.response && !!signed.response.twoFactorRedirect });
    for (const cookie of signed.headers.getSetCookie()) res.headers.append("Set-Cookie", cookie);
    return res;
  } catch {
    // The account is made; the person signs in on the sign-in page.
    return NextResponse.json({ ok: true, signIn: true });
  }
}
