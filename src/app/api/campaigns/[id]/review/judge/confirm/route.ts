import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { memberId } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";
import { isGateKey, isJudgement } from "@/lib/review/gates";
import { confirmJudgement } from "@/lib/review/judge";
import { headsOf } from "@/lib/review/store";

const Body = z.object({
  gate: z.string(),
  agree: z.boolean(),
  note: z.string().trim().max(1000).optional(),
});

// A person's verdict on the review agent's score of one gate: agree, or overrule with a reason. Only a score of the
// live versions as they are now counts. A signer's: the team lead and up.
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "team_lead");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success || !isGateKey(parsed.data.gate) || !isJudgement(parsed.data.gate)) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member of this workspace" }, { status: 403 });
  const heads = await headsOf(d, guard.campaign.id);
  const out = await confirmJudgement(d, guard.campaign.id, { gate: parsed.data.gate, heads: heads.map((h) => h.id), by: me, agree: parsed.data.agree, note: parsed.data.note ?? null });
  if (!out.ok) return NextResponse.json({ error: out.error }, { status: out.status });
  return NextResponse.json({ passed: out.passed });
}
