import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { refuseWithout } from "@/lib/access/guard";
import { crewRuntimeFor } from "@/lib/crew/campaign";
import { memberId } from "@/lib/create/store";
import { flowError } from "@/lib/flow/http";
import { runOnce } from "@/lib/flow/server";
import { ensureFlow } from "@/lib/flow/store";
import { guardCampaign } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";
import { serverPrefs } from "@/lib/i18n/server";
import { aiClosed } from "@/lib/tenant/approval";

export const dynamic = "force-dynamic";

// Run the flow: every node a change reached, in dependency order, each model node as a governed call (brand locks,
// DLP on the hub, approvals, the space's switch, level and caps, the sandbox without a key, the call log). The run
// is kept with each node's result and cost, and told in the campaign's thread.

const Body = z.object({ revision: z.number().int().min(0) });

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const closed = await aiClosed();
  if (closed) return closed;
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const refused = await refuseWithout(guard.session, "connector", `${guard.campaign.title}: flow run`);
  if (refused) return refused;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  if (!guard.campaign.hubProject) return NextResponse.json({ error: "this space has no hub project: the DLP policy cannot be checked" }, { status: 409 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member" }, { status: 403 });
  try {
    const flow = await ensureFlow(d, guard.campaign, me);
    if (flow.revision !== parsed.data.revision) return NextResponse.json({ error: "the canvas changed since you opened it: reload it" }, { status: 409 });
    const hub = hubAs(guard.session.token);
    const { store } = await crewRuntimeFor(d, guard.campaign, hub);
    const { t } = await serverPrefs();
    const { runId, outcome } = await runOnce(d, guard.campaign, flow, { session: guard.session, memberId: me, hub }, store as never, t);
    return NextResponse.json({ runId, status: outcome.status, made: outcome.made.length, costUsd: outcome.costUsd, estimateUsd: outcome.estimateUsd });
  } catch (x) {
    return flowError(x);
  }
}
