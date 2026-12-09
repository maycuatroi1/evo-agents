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
import { approvable, approvalHolds } from "@/lib/review/gates";
import { redoAnswer, type OpenPin } from "@/lib/review/redo";
import { sign } from "@/lib/review/signoff";
import { openPinsOf, reviewOf } from "@/lib/review/store";
import { reviewView } from "@/lib/review/view";
import { brandImageAsk } from "@/lib/rules/checker";
import { displayName, recordDesk, signoffEvents, type DeskStore } from "@/lib/thread/record";

const Body = z.object({
  decision: z.enum(["approved", "changes_requested"]),
  note: z.string().trim().max(2000).optional(),
});

// The pre-publish review of a campaign: the gates on its live versions and the sign-off along the campaign's chain. A
// view reads the kept DLP inspection; only a signature, or a check asked at /review/dlp, sends the text to the hub. Who
// may sign a level is the chain's to say (a least role, or one named person), so the route lets any member through and
// the sign-off decides.
export async function GET(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "viewer");
  if (!guard.ok) return guard.response;
  const review = await reviewOf(db(), guard.campaign, hubAs(guard.session.token));
  return NextResponse.json(await reviewView(db(), review, guard.session.login, guard.role));
}

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const me = await memberId(db(), guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member of this workspace" }, { status: 403 });
  const { campaign } = guard;
  const hub = hubAs(guard.session.token);
  const review = await reviewOf(db(), campaign, hub, { inspect: true, askImages: brandImageAsk(db(), { spaceId: campaign.spaceId, spaceSlug: campaign.space, hubProject: campaign.hubProject }, hub, guard.session.login, me) });
  const holds = approvalHolds(review.gates, review.placeholders);
  const signed = sign(review.signoff, { id: me, role: guard.role }, parsed.data.decision, review.headIds, approvable(review.gates, review.placeholders), parsed.data.note, holds);
  if (!signed.ok) return NextResponse.json({ error: signed.error }, { status: signed.status });
  const s = signed.signature;
  const status = s.decision === "changes_requested" ? "returned" : s.final ? "approved" : "in_review";
  try {
    await db().transaction(async (tx) => {
      await tx.insert(reviewHistory).values({
        campaignId: campaign.id,
        round: s.round,
        heads: s.heads,
        versionId: s.heads[0] ?? null,
        tier: s.tier,
        label: s.label ?? null,
        decision: s.decision,
        final: s.final ?? false,
        note: s.note ?? null,
        actorId: s.actorId,
      });
      await tx.update(campaigns).set({ status }).where(eq(campaigns.id, campaign.id));
    });
  } catch (e) {
    if (isUniqueViolation(e)) return NextResponse.json({ error: "someone signed this level first: reload" }, { status: 409 });
    throw e;
  }
  const by = await displayName(db(), guard.session.login);
  const pins = s.decision === "changes_requested" ? await openPinsOf(db(), review.heads, guard.campaign.id) : [];
  const redo = await threadSigned(guard.campaign, guard.session, { tier: s.tier, label: s.label ?? s.tier, decision: s.decision, note: s.note, status, by }, pins);
  return NextResponse.json({ signature: s, status, redo }, { status: 201 });
}

/** The signature in the campaign thread. The last level's approval also answers the crew's final approval when it
 * waits; a request for changes at any level answers it with `redo`, the note and the open pins, so the crew does the
 * work again. Answers the tasks sent back, or null when no crew waited. */
async function threadSigned(
  campaign: Parameters<typeof crewRuntimeFor>[1],
  session: { token: string; login: string },
  s: { tier: string; label: string; decision: string; note?: string | null; status: string; by: string },
  pins: OpenPin[],
): Promise<string[] | null> {
  try {
    const { runtime, store } = await crewRuntimeFor(db(), campaign, hubAs(session.token));
    await recordDesk(store as unknown as DeskStore, (cur) => signoffEvents(cur, s));
    const cur = (await store.read()).state;
    const pending = cur.interrupts;
    if (pending.length !== 1 || pending[0]!.reason !== "approval") return null;
    if (s.status === "approved") {
      await runtime.start({ resume: [{ interruptId: pending[0]!.id, status: "resolved", payload: { approved: true, ...(s.note ? { note: s.note } : {}) } }] });
      return null;
    }
    if (s.decision !== "changes_requested" || !s.note) return null;
    const tasks = cur.order.map((k) => cur.tasks[k]).filter((t) => t !== undefined).map((t) => ({ key: t.key, format: t.format ?? null }));
    const answer = redoAnswer(tasks, { level: s.label, by: s.by, note: s.note, pins });
    if (!answer.redo.length) return null;
    await runtime.start({ resume: [{ interruptId: pending[0]!.id, status: "resolved", payload: answer }], by: session.login });
    return answer.redo;
  } catch (e) {
    console.warn("the sign-off could not write to the campaign thread:", e instanceof Error ? e.message : e);
    return null;
  }
}
