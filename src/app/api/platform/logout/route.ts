import { NextResponse } from "next/server";
import { controlDb } from "@/db/control/client";
import { PLATFORM_COOKIE, signOutPlatform } from "@/lib/platform/admins";
import { cookieOf, rootOnly, sessionCookie } from "@/lib/platform/http";

// The console's sign-out (root domain only).
export async function POST(req: Request) {
  const refused = rootOnly(req, { write: true });
  if (refused) return refused;
  await signOutPlatform(controlDb(), cookieOf(req, PLATFORM_COOKIE));
  const res = NextResponse.json({ ok: true });
  res.cookies.set(sessionCookie("", null));
  return res;
}
