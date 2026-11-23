import { NextResponse } from "next/server";
import { config } from "@/lib/config";
import { authorizeUrl, newState } from "@/lib/sso";

export async function GET(req: Request) {
  const state = newState();
  const target = await authorizeUrl(config(), state);
  const res = NextResponse.redirect(new URL(target, req.url));
  res.cookies.set("ws_state", state, { httpOnly: true, sameSite: "lax", path: "/", maxAge: 600 });
  return res;
}
