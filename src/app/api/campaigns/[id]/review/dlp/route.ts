import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardCampaign } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";
import { allPassed } from "@/lib/review/gates";
import { reviewOf } from "@/lib/review/store";
import { signers } from "@/lib/thread/record";

// Inspect the live versions' text on the hub now and keep the answer: for a signer who wants the DLP gate's verdict
// before signing. Viewers read the kept answer through GET /review and never send the text themselves.
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "team_lead");
  if (!guard.ok) return guard.response;
  const review = await reviewOf(db(), guard.campaign, hubAs(guard.session.token), { inspect: true });
  const people = await signers(db(), review.signoff.signed.map((x) => x.actorId), guard.session.login);
  return NextResponse.json({ ...review, ...people, role: guard.role, gatesPassed: allPassed(review.gates) });
}
