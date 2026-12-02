import { NextResponse } from "next/server";
import { resolveSession } from "@/lib/session";

export async function GET() {
  const r = await resolveSession();
  if (!r) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  if (r.kind === "mfa-setup") return NextResponse.json({ login: r.login, admin: false, mfa_setup_required: true });
  return NextResponse.json({ login: r.session.login, admin: r.session.admin, expires_at: r.session.expiresAt, mfa_setup_required: false });
}
