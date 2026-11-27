import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad, body, login as asLogin, refused } from "@/lib/access/http";
import { syncAfter } from "@/lib/access/run-sync";
import { deactivate } from "@/lib/access/store";

// Deactivate a person and move their assets, campaigns and video cuts to the heir; the hub grants the app gave them
// are taken back.
export async function POST(req: Request, ctx: { params: Promise<{ login: string }> }) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const { login } = await ctx.params;
  const b = await body(req);
  const heir = asLogin(b?.heir);
  if (!heir) return bad("heir is required");
  const d = db();
  try {
    const moved = await deactivate(d, guard.actor, { login, heir, keepName: b?.keepName !== false });
    return NextResponse.json({ ok: true, moved, sync: await syncAfter(d, guard.actor) });
  } catch (e) {
    return refused(e);
  }
}
