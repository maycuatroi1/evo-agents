import { config } from "@/lib/config";
import { redirectTo } from "@/lib/session";
import { authorizeUrl, newState } from "@/lib/sso";

export async function GET() {
  const state = newState();
  const target = await authorizeUrl(config(), state);
  const res = redirectTo(target);
  res.cookies.set("ws_state", state, { httpOnly: true, sameSite: "lax", path: "/", maxAge: 600 });
  return res;
}
