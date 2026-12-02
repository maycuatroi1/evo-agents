import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { listInvites } from "@/lib/auth/invites";

// The invitations of the last 90 days, with what became of each: open, accepted, revoked or expired.
export async function GET(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  return NextResponse.json({ invites: await listInvites(db()) }, { headers: { "Cache-Control": "no-store" } });
}
