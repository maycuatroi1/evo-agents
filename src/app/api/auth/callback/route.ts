import { eq } from "drizzle-orm";
import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { members } from "@/db/schema";
import { IDP, syncAfter } from "@/lib/access/run-sync";
import { signIn } from "@/lib/access/store";
import { accountForSso, memberForSso } from "@/lib/auth/accounts";
import { hubSessionFor } from "@/lib/auth/hub-session";
import { authFor } from "@/lib/auth/instance";
import { config } from "@/lib/config";
import { redirectTo } from "@/lib/session";
import { identify } from "@/lib/sso";
import { currentOrg } from "@/lib/tenant/request";

// The return of an SSO sign-in (the platform's OIDC provider, or the dev stand-in in development and test). The
// person is found or made a member of the organization, their sign-in account is linked, and the organization's
// Better Auth instance gives them its session cookie, as a password sign-in would. The hub session is made at once
// with the organization's hub app, under the member's fixed hub subject.

export async function GET(req: Request) {
  const url = new URL(req.url);
  const cfg = config();
  const state = url.searchParams.get("state");
  const code = url.searchParams.get("code");
  const jar = req.headers.get("cookie") ?? "";
  const expected = /(?:^|; )ws_state=([^;]+)/.exec(jar)?.[1];
  if (!code || !state || state !== expected) return NextResponse.json({ error: "bad sign-in state" }, { status: 400 });
  try {
    const org = await currentOrg();
    const auth = authFor(org);
    const { who, profile } = await identify(cfg, code);
    const d = db();
    const member = await memberForSso(d, org, who, profile);
    if (member.status === "deactivated") return NextResponse.json({ error: "this account is deactivated" }, { status: 403 });
    // The roles of everyone follow their IdP groups; the dev stand-in's DEV_SSO_ADMIN makes it an admin of this
    // organization (never of the hub).
    const access = await signIn(d, { login: member.hubLogin, name: who.name, email: profile.email, groups: profile.groups });
    if (!access.ok) return NextResponse.json({ error: "this account is deactivated" }, { status: 403 });
    if (cfg.sso === "dev" && cfg.devUser.admin) await d.update(members).set({ workspaceRole: "admin" }).where(eq(members.id, member.id));
    const userId = await accountForSso(d, auth, member, who, profile);
    const made = await auth.api.workspaceSignInAs({ body: { userId }, returnHeaders: true });
    await hubSessionFor(d, org, made.response.sessionId, member, { hubUrl: cfg.hubUrl, sessionKey: cfg.sessionKey });
    // The hub grants follow the roles the groups just gave, so a person new to a space can run its crew at once.
    await syncAfter(d, IDP, { quiet: true });
    const res = redirectTo("/");
    for (const cookie of made.headers.getSetCookie()) res.headers.append("Set-Cookie", cookie);
    res.cookies.delete("ws_state");
    return res;
  } catch {
    return NextResponse.json({ error: "sign-in failed" }, { status: 502 });
  }
}
