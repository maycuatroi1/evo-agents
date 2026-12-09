import { NextResponse } from "next/server";
import { mcpOrg, oauthDeps, signedInMember } from "@/lib/mcp/http";
import { CONSENT_PATH, RETURN_COOKIE, RETURN_COOKIE_SECONDS, authorizeParams, checkAuthorize, decide } from "@/lib/mcp/oauth";
import { sameOrigin } from "@/lib/same-origin";

export const dynamic = "force-dynamic";

/** The authorization endpoint: a checked request goes to the consent screen, through the organization's own sign-in
 * when nobody is signed in on this subdomain yet. */
export async function GET(req: Request) {
  const o = await mcpOrg();
  const params = authorizeParams(new URL(req.url).searchParams);
  const checked = await checkAuthorize(params, oauthDeps(o));
  if (!checked.ok) return checked.response;
  const member = await signedInMember(o.db);
  if (member) return NextResponse.redirect(`${o.issuer}${CONSENT_PATH}?${params}`, 303);
  const res = NextResponse.redirect(`${o.issuer}/sign-in`, 303);
  res.cookies.set(RETURN_COOKIE, params.toString(), {
    httpOnly: true,
    sameSite: "lax",
    secure: o.issuer.startsWith("https:"),
    path: "/",
    maxAge: RETURN_COOKIE_SECONDS,
  });
  return res;
}

/** The consent screen's answer: allow gives the assistant a code, deny an access_denied. */
export async function POST(req: Request) {
  if (!sameOrigin(req)) return NextResponse.json({ error: "cross-origin write refused" }, { status: 403 });
  const o = await mcpOrg();
  const member = await signedInMember(o.db);
  if (!member) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const form = await req.formData().catch(() => null);
  if (!form) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const fields = new URLSearchParams();
  for (const [k, v] of form) if (typeof v === "string") fields.set(k, v);
  return decide(authorizeParams(fields), member, fields.get("decision") === "allow", oauthDeps(o));
}
