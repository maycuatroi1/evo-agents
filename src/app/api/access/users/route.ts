import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { ROLE_RANK, type Role } from "@/db/access";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad, body, refused, str } from "@/lib/access/http";
import { isWorkspaceRole } from "@/lib/access/model";
import { listUsers } from "@/lib/access/store";
import { inviteDeps } from "@/lib/auth/invite-deps";
import { createInvite } from "@/lib/auth/invites";
import { currentOrg } from "@/lib/tenant/request";

// The Users tab: every member with their role, spaces, what they own and what their profile lets them do.
export async function GET(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  return NextResponse.json({ users: await listUsers(db()), me: guard.actor.login }, { headers: { "Cache-Control": "no-store" } });
}

const isSpaceRole = (v: unknown): v is Role => typeof v === "string" && Object.hasOwn(ROLE_RANK, v);

// Invite a person by email: their workspace role and, if given, a brand space with their role in it. They get a link
// to this organization's subdomain, good once for seven days.
export async function POST(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const b = await body(req);
  const email = str(b?.email, 254);
  const space = b?.space == null || b.space === "" ? null : str(b.space, 80);
  if (!email || !isWorkspaceRole(b?.role)) return bad("email and role are required");
  if (space && !isSpaceRole(b?.spaceRole)) return bad("a brand space needs a role in it");
  try {
    const org = await currentOrg();
    const made = await createInvite(db(), org, inviteDeps(org), guard.actor, {
      email,
      name: str(b?.name, 80) ?? "",
      role: b.role,
      space,
      spaceRole: space ? (b?.spaceRole as Role) : null,
    });
    return NextResponse.json({ ok: true, id: made.id, expiresAt: made.expiresAt.toISOString() }, { status: 201 });
  } catch (e) {
    return refused(e);
  }
}
