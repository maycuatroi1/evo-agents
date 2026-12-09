import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad } from "@/lib/access/http";
import { revokeConnection } from "@/lib/mcp/store";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Revoke one connection: its tokens open nothing from the next call on. */
export async function DELETE(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const { id } = await params;
  if (!UUID.test(id)) return bad("unknown connection", 404);
  if (!(await revokeConnection(db(), guard.actor, id))) return bad("no live connection by that id", 404);
  return NextResponse.json({ revoked: 1 });
}
