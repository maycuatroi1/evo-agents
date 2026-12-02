import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { bad, body } from "@/lib/access/http";
import { memberId } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";
import { PilotError, rateSignoff } from "@/lib/pilot/store";

// The score (1 to 5) a signer gives the sign-off they just made; the Pilot screen averages it.
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const b = await body(req);
  if (!b || typeof b.score !== "number") return bad("score: a whole number from 1 to 5");
  const me = await memberId(db(), guard.session.login);
  if (!me) return bad("not a member of this workspace", 403);
  try {
    await rateSignoff(db(), guard.campaign.id, me, b.score);
  } catch (e) {
    if (e instanceof PilotError) return bad(e.message, e.status);
    throw e;
  }
  return NextResponse.json({ ok: true });
}
