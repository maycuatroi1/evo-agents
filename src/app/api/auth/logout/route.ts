import { NextResponse } from "next/server";
import { config } from "@/lib/config";
import { hubFetch } from "@/lib/hub";
import { sameOrigin } from "@/lib/same-origin";
import { COOKIE, currentSession } from "@/lib/session";

export async function POST(req: Request) {
  if (!sameOrigin(req)) return NextResponse.json({ error: "cross-origin write refused" }, { status: 403 });
  const session = await currentSession();
  if (session) await hubFetch(config().hubUrl, session.token, "/v1/auth/logout", { method: "POST" }).catch(() => null);
  const res = NextResponse.json({ ok: true });
  res.cookies.delete(COOKIE);
  return res;
}
