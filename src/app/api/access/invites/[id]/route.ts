import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad, refused } from "@/lib/access/http";
import { revokeInvite } from "@/lib/auth/invites";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

// Revoke an invitation not yet accepted: its link stops working at once.
export async function DELETE(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const { id } = await params;
  if (!UUID.test(id)) return bad("no such invitation", 404);
  try {
    await revokeInvite(db(), guard.actor, id);
  } catch (e) {
    return refused(e);
  }
  return NextResponse.json({ ok: true });
}
