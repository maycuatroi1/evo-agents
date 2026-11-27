import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { refused } from "@/lib/access/http";
import { syncAfter } from "@/lib/access/run-sync";
import { reactivate } from "@/lib/access/store";

// Undo a deactivation within 30 days.
export async function POST(req: Request, ctx: { params: Promise<{ login: string }> }) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const { login } = await ctx.params;
  const d = db();
  try {
    await reactivate(d, guard.actor, login);
  } catch (e) {
    return refused(e);
  }
  return NextResponse.json({ ok: true, sync: await syncAfter(d, guard.actor) });
}
