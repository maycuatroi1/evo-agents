import { NextResponse } from "next/server";
import { eq } from "drizzle-orm";
import { z } from "zod";
import { db } from "@/db/client";
import { isUniqueViolation } from "@/db/errors";
import { campaigns, reviewHistory } from "@/db/schema";
import { memberId } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";
import { allPassed } from "@/lib/review/gates";
import { sign } from "@/lib/review/signoff";
import { reviewOf } from "@/lib/review/store";

const Body = z.object({
  decision: z.enum(["approved", "changes_requested"]),
  note: z.string().trim().max(2000).optional(),
});

// The pre-publish review of a campaign: the seven gates on its live versions and the three-level sign-off. A view reads
// the kept DLP inspection; only a signature, or a check asked at /review/dlp, sends the text to the hub.
export async function GET(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "viewer");
  if (!guard.ok) return guard.response;
  const review = await reviewOf(db(), guard.campaign, hubAs(guard.session.token));
  return NextResponse.json({ ...review, role: guard.role, gatesPassed: allPassed(review.gates) });
}

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "team_lead");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const me = await memberId(db(), guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member of this workspace" }, { status: 403 });
  const { campaign } = guard;
  const review = await reviewOf(db(), campaign, hubAs(guard.session.token), { inspect: true });
  const signed = sign(review.signoff, { id: me, role: guard.role }, parsed.data.decision, review.headIds, allPassed(review.gates), parsed.data.note);
  if (!signed.ok) return NextResponse.json({ error: signed.error }, { status: signed.status });
  const s = signed.signature;
  const status = s.decision === "changes_requested" ? "returned" : s.tier === "cmo" ? "approved" : "in_review";
  try {
    await db().transaction(async (tx) => {
      await tx.insert(reviewHistory).values({
        campaignId: campaign.id,
        round: s.round,
        heads: s.heads,
        versionId: s.heads[0] ?? null,
        tier: s.tier,
        decision: s.decision,
        note: s.note ?? null,
        actorId: s.actorId,
      });
      await tx.update(campaigns).set({ status }).where(eq(campaigns.id, campaign.id));
    });
  } catch (e) {
    if (isUniqueViolation(e)) return NextResponse.json({ error: "someone signed this level first: reload" }, { status: 409 });
    throw e;
  }
  return NextResponse.json({ signature: s, status }, { status: 201 });
}
