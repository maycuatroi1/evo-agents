import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad, body, login, refused, str } from "@/lib/access/http";
import { isWorkspaceRole } from "@/lib/access/model";
import { invite, listUsers } from "@/lib/access/store";

// The Users tab: every member with their role, spaces, what they own and what their profile lets them do.
export async function GET(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  return NextResponse.json({ users: await listUsers(db()), me: guard.actor.login }, { headers: { "Cache-Control": "no-store" } });
}

// Invite a person by hand, with the role they get at their first sign-in.
export async function POST(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const b = await body(req);
  const who = login(b?.login);
  const email = str(b?.email, 254);
  if (!who || !email || !/^[^@\s]+@[^@\s]+$/.test(email) || !isWorkspaceRole(b?.role)) return bad("login, email and role are required");
  try {
    await invite(db(), guard.actor, { login: who, email, name: str(b?.name) ?? who, role: b.role });
  } catch (e) {
    return refused(e);
  }
  return NextResponse.json({ ok: true }, { status: 201 });
}
