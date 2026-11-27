import { NextResponse } from "next/server";
import { eq } from "drizzle-orm";
import { z } from "zod";
import { db } from "@/db/client";
import { isUniqueViolation } from "@/db/errors";
import { campaigns, reviewHistory } from "@/db/schema";
import { memberId } from "@/lib/create/store";
import { crewRuntimeFor } from "@/lib/crew/campaign";
import { guardCampaign } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";
import { allPassed } from "@/lib/review/gates";
import { sign } from "@/lib/review/signoff";
import { reviewOf } from "@/lib/review/store";
import { brandImageAsk } from "@/lib/rules/checker";
import { displayName, recordDesk, signers, signoffEvents, type DeskStore } from "@/lib/thread/record";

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
  const people = await signers(db(), review.signoff.signed.map((x) => x.actorId), guard.session.login);
  return NextResponse.json({ ...review, ...people, role: guard.role, gatesPassed: allPassed(review.gates) });
}

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "team_lead");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const me = await memberId(db(), guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member of this workspace" }, { status: 403 });
  const { campaign } = guard;
  const hub = hubAs(guard.session.token);
  const review = await reviewOf(db(), campaign, hub, { inspect: true, askImages: brandImageAsk(db(), { spaceId: campaign.spaceId, spaceSlug: campaign.space, hubProject: campaign.hubProject }, hub, guard.session.login, me) });
  const failing = review.gates.filter((g) => !g.passed);
  const signed = sign(review.signoff, { id: me, role: guard.role }, parsed.data.decision, review.headIds, allPassed(review.gates), parsed.data.note, failing);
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
  await threadSigned(guard.campaign, guard.session, { tier: s.tier, decision: s.decision, note: s.note, status, by: await displayName(db(), guard.session.login) });
  return NextResponse.json({ signature: s, status }, { status: 201 });
}

/** The signature in the campaign thread; the CMO's approval also answers the crew's final approval when it waits. */
async function threadSigned(
  campaign: Parameters<typeof crewRuntimeFor>[1],
  session: { token: string },
  s: { tier: string; decision: string; note?: string | null; status: string; by: string },
) {
  try {
    const { runtime, store } = await crewRuntimeFor(db(), campaign, hubAs(session.token));
    await recordDesk(store as unknown as DeskStore, (cur) => signoffEvents(cur, s));
    if (s.status !== "approved") return;
    const pending = (await store.read()).state.interrupts;
    if (pending.length === 1 && pending[0]!.reason === "approval") {
      await runtime.start({ resume: [{ interruptId: pending[0]!.id, status: "resolved", payload: { approved: true, ...(s.note ? { note: s.note } : {}) } }] });
    }
  } catch (e) {
    console.warn("the sign-off could not write to the campaign thread:", e instanceof Error ? e.message : e);
  }
}
