import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { IDP, syncAfter } from "@/lib/access/run-sync";
import { signIn } from "@/lib/access/store";
import { config } from "@/lib/config";
import { exchangeAppSession } from "@/lib/hub";
import { COOKIE, cookieOptions, packSession, redirectTo } from "@/lib/session";
import { identify } from "@/lib/sso";
import { currentOrg } from "@/lib/tenant/request";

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
    // The organization's own hub app signs the exchange; one the platform has not registered on the hub yet has none.
    if (!org.hubAppSecret) return NextResponse.json({ error: "this organization is not set up on the hub yet" }, { status: 503 });
    const { who, profile } = await identify(cfg, code);
    const hub = await exchangeAppSession({ hubUrl: cfg.hubUrl, appName: org.hubApp, appSecret: org.hubAppSecret }, who);
    // A deactivated person gets no session cookie; the roles of everyone else follow their IdP groups.
    const d = db();
    const access = await signIn(d, { login: hub.login, name: who.name, email: profile.email, groups: profile.groups });
    if (!access.ok) return NextResponse.json({ error: "this account is deactivated" }, { status: 403 });
    // The hub grants follow the roles the groups just gave, so a person new to a space can run its crew at once.
    await syncAfter(d, IDP, { quiet: true });
    const res = redirectTo("/");
    res.cookies.set(
      COOKIE,
      packSession(cfg.sessionKey, {
        org: org.slug,
        token: hub.token,
        login: hub.login,
        name: who.name,
        admin: hub.admin || cfg.devUser.admin,
        expiresAt: hub.expires_at,
      }),
      cookieOptions(hub.expires_at),
    );
    res.cookies.delete("ws_state");
    return res;
  } catch {
    return NextResponse.json({ error: "sign-in failed" }, { status: 502 });
  }
}
