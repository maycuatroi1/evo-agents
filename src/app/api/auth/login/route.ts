import { headers } from "next/headers";
import { authFor } from "@/lib/auth/instance";
import { isConnectionId } from "@/lib/auth/sso-connections";
import { config } from "@/lib/config";
import { redirectTo } from "@/lib/session";
import { devAuthorizeUrl, newState } from "@/lib/sso";
import { currentOrg } from "@/lib/tenant/request";

// "Sign in with your company account": to the organization's own IdP, through the connection asked for (?provider=oidc
// or saml) or the first one turned on. The dev stand-in (development and test only) goes straight to its callback.
export async function GET(req: Request) {
  if (config().sso === "dev") {
    const state = newState();
    const res = redirectTo(devAuthorizeUrl(state));
    res.cookies.set("ws_state", state, { httpOnly: true, sameSite: "lax", path: "/", maxAge: 600 });
    return res;
  }
  try {
    const auth = authFor(await currentOrg());
    await auth.ssoRegistry.refresh();
    const asked = new URL(req.url).searchParams.get("provider");
    const providerId = isConnectionId(asked) && auth.ssoRegistry.isEnabled(asked) ? asked : auth.ssoRegistry.anyEnabled()[0];
    if (!providerId) return redirectTo("/sign-in?error=SSO_OFF");
    const started = await auth.api.signInSSO({
      body: { providerId, callbackURL: "/", errorCallbackURL: "/sign-in" },
      headers: await headers(),
      returnHeaders: true,
    });
    const res = redirectTo(started.response.url);
    for (const cookie of started.headers.getSetCookie()) res.headers.append("Set-Cookie", cookie);
    return res;
  } catch (e) {
    console.error("sso sign-in did not start:", e instanceof Error ? e.message : e);
    return redirectTo("/sign-in?error=SSO_FAILED");
  }
}
