import { NextResponse } from "next/server";
import { atLeast } from "@/db/access";
import { db } from "@/db/client";
import { parseBulk } from "@/lib/assets/rights";
import { applyBulk } from "@/lib/assets/store";
import { guardSpaceRow } from "@/lib/guard";

// A bulk action on the assets picked on the board: tag, untag, add to or take out of a collection (a member), or set
// usage rights (a team lead and above, audited). Ids of another space are left alone.
export async function POST(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "member");
  if (!guard.ok) return guard.response;
  const parsed = parseBulk(await req.json().catch(() => null));
  if (!parsed.ok) return NextResponse.json({ error: parsed.error }, { status: 400 });
  if (parsed.action.kind === "rights" && !atLeast(guard.role, "team_lead")) {
    return NextResponse.json({ error: "a team lead or above sets usage rights" }, { status: 403 });
  }
  const out = await applyBulk(db(), guard.space.id, parsed.ids, parsed.action, { login: guard.session.login, name: guard.session.name ?? guard.session.login });
  if ("error" in out) return NextResponse.json(out, { status: 404 });
  return NextResponse.json(out);
}
