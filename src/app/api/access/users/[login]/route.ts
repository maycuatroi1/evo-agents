import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad, body, refused } from "@/lib/access/http";
import { isWorkspaceRole } from "@/lib/access/model";
import { syncAfter } from "@/lib/access/run-sync";
import { setRole } from "@/lib/access/store";

// Change a person's workspace role; their hub grants follow.
export async function PATCH(req: Request, ctx: { params: Promise<{ login: string }> }) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const { login } = await ctx.params;
  const b = await body(req);
  if (!isWorkspaceRole(b?.role)) return bad("role must be admin, author or reader");
  const d = db();
  try {
    await setRole(d, guard.actor, login, b.role);
  } catch (e) {
    return refused(e);
  }
  return NextResponse.json({ ok: true, sync: await syncAfter(d, guard.actor) });
}
