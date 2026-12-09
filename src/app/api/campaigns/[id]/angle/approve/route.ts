import { and, eq, sql } from "drizzle-orm";
import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { creativeSteps } from "@/db/schema";
import { angleApprovalRefusal, approveAngle } from "@/lib/create/angle";
import { angleState, memberId } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";
import { deskStoreFor } from "@/lib/thread/campaign";
import { deskTool, displayName, recordSafely } from "@/lib/thread/record";

// The angle's approval, a step of its own: a Creative Director or the CMO signs the angle's current version at its
// total, once the scorecard reaches 28/35. Translate and Execute open only then; a later change to the angle makes a
// new version the approval does not cover.
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member of this workspace" }, { status: 403 });
  const state = await angleState(d, guard.campaign.id);
  const refusal = angleApprovalRefusal(state, guard.role);
  if (refusal) return NextResponse.json({ error: refusal.error }, { status: refusal.status });
  const name = await displayName(d, guard.session.login);
  const approval = approveAngle(state, { memberId: me, name });
  const saved = await d
    .update(creativeSteps)
    .set({ payload: sql`${creativeSteps.payload} || jsonb_build_object('approval', ${JSON.stringify(approval)}::jsonb)` })
    .where(
      and(
        eq(creativeSteps.campaignId, guard.campaign.id),
        eq(creativeSteps.step, "angle"),
        eq(creativeSteps.score, approval.total),
        sql`coalesce((${creativeSteps.payload}->>'version')::int, 0) = ${approval.version}`,
      ),
    )
    .returning({ id: creativeSteps.id });
  if (!saved.length) return NextResponse.json({ error: "the angle changed since you read it: reload" }, { status: 409 });
  await recordSafely(deskStoreFor(d, guard.campaign, guard.session.token), (cur) =>
    deskTool(cur, 0, "angle_approval", { version: approval.version, total: approval.total }, { by: name, at: approval.at }),
  );
  return NextResponse.json({ approval }, { status: 201 });
}
