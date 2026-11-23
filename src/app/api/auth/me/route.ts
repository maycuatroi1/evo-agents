import { NextResponse } from "next/server";
import { currentSession } from "@/lib/session";

export async function GET() {
  const session = await currentSession();
  if (!session) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  return NextResponse.json({ login: session.login, admin: session.admin, expires_at: session.expiresAt });
}
