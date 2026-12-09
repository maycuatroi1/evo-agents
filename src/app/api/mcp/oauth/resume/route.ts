import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { mcpOrg } from "@/lib/mcp/http";
import { AUTHORIZE_PATH, RETURN_COOKIE, authorizeParams } from "@/lib/mcp/oauth";

export const dynamic = "force-dynamic";

/** Back from the sign-in to the authorization request it interrupted; the request is checked again there. */
export async function GET() {
  const o = await mcpOrg();
  const held = (await cookies()).get(RETURN_COOKIE)?.value ?? "";
  const params = authorizeParams(new URLSearchParams(held));
  const res = NextResponse.redirect(params.size ? `${o.issuer}${AUTHORIZE_PATH}?${params}` : `${o.issuer}/`, 303);
  res.cookies.delete(RETURN_COOKIE);
  return res;
}
