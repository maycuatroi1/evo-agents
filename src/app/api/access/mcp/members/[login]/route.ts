import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad, login as loginOf } from "@/lib/access/http";
import { revokeMember } from "@/lib/mcp/store";

/** Revoke every connection of a person at once. */
export async function DELETE(req: Request, { params }: { params: Promise<{ login: string }> }) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const login = loginOf(decodeURIComponent((await params).login));
  if (!login) return bad("bad login");
  const revoked = await revokeMember(db(), guard.actor, login);
  if (revoked === null) return bad("unknown person", 404);
  return NextResponse.json({ revoked });
}
