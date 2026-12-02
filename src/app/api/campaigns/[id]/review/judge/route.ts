import { NextResponse } from "next/server";
import { eq } from "drizzle-orm";
import { z } from "zod";
import { db } from "@/db/client";
import { creativeSteps } from "@/db/schema";
import { imcPlanOf } from "@/lib/create/imc";
import { memberId } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";
import { isGateKey, isJudgement, type GateKey } from "@/lib/review/gates";
import { askJudgements } from "@/lib/review/judge";
import { deliverableText, headsOf, reviewConfigOf } from "@/lib/review/store";
import { aiClosed } from "@/lib/tenant/approval";

const Body = z.object({ gates: z.array(z.string()).max(20).optional() }).nullable();

// Ask the review agent to score the judgement gates on the live versions, in one task run of the space's hub project.
// The scores wait for a person to confirm or overrule them (/review/judge/confirm). A signer's: the team lead and up.
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const closed = await aiClosed();
  if (closed) return closed;
  const guard = await guardCampaign(req, (await ctx.params).id, "team_lead");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  const { campaign } = guard;
  const config = await reviewConfigOf(d, campaign.id);
  const asked = parsed.data?.gates?.filter(isGateKey) ?? null;
  const gates = config.gates.filter((g): g is GateKey => isJudgement(g) && (!asked || asked.includes(g)));
  if (!gates.length) return NextResponse.json({ error: "no judgement gate is on for this campaign" }, { status: 409 });
  const heads = await headsOf(d, campaign.id);
  if (!heads.length) return NextResponse.json({ error: "no live version to judge" }, { status: 409 });
  const steps = await d.select({ step: creativeSteps.step, payload: creativeSteps.payload }).from(creativeSteps).where(eq(creativeSteps.campaignId, campaign.id));
  const kpis = imcPlanOf(steps.find((s) => s.step === "research")?.payload)?.kpis ?? null;
  const out = await askJudgements(d, campaign, hubAs(guard.session.token), {
    gates,
    heads: heads.map((h) => h.id),
    deliverables: deliverableText(heads),
    formats: heads.map((h) => h.format),
    kpis,
    askedBy: me,
  });
  if (!out.ok) return NextResponse.json({ error: out.reason }, { status: 502 });
  return NextResponse.json({ scored: out.scored, taskId: out.taskId });
}
