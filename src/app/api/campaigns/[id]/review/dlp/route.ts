import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { memberId } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";
import { allPassed } from "@/lib/review/gates";
import { reviewOf } from "@/lib/review/store";
import { brandImageAsk } from "@/lib/rules/checker";
import { signers } from "@/lib/thread/record";

// Inspect the live versions' text on the hub now and keep the answer, and ask or read the brand rules' image checks:
// for a signer who wants the gates' verdict before signing. Viewers read the kept answer through GET /review and never send the text themselves.
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "team_lead");
  if (!guard.ok) return guard.response;
  const me = await memberId(db(), guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member of this workspace" }, { status: 403 });
  const { campaign } = guard;
  const hub = hubAs(guard.session.token);
  const askImages = brandImageAsk(db(), { spaceId: campaign.spaceId, spaceSlug: campaign.space, hubProject: campaign.hubProject }, hub, guard.session.login, me);
  const review = await reviewOf(db(), campaign, hub, { inspect: true, askImages });
  const people = await signers(db(), review.signoff.signed.map((x) => x.actorId), guard.session.login);
  return NextResponse.json({ ...review, ...people, role: guard.role, gatesPassed: allPassed(review.gates) });
}
