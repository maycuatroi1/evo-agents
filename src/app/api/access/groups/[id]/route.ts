import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad, refused } from "@/lib/access/http";
import { syncAfter } from "@/lib/access/run-sync";
import { deleteMapping } from "@/lib/access/store";

export async function DELETE(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const { id } = await ctx.params;
  if (!/^[0-9a-f-]{36}$/.test(id)) return bad("no such mapping", 404);
  try {
    await deleteMapping(db(), guard.actor, id);
  } catch (e) {
    return refused(e);
  }
  return NextResponse.json({ ok: true, sync: await syncAfter(db(), guard.actor) });
}
