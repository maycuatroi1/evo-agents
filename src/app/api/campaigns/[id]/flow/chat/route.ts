import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { crewRuntimeFor } from "@/lib/crew/campaign";
import { memberId } from "@/lib/create/store";
import { flowError } from "@/lib/flow/http";
import { askFlowCrew } from "@/lib/flow/server";
import { ensureFlow } from "@/lib/flow/store";
import { guardCampaign } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";
import { serverPrefs } from "@/lib/i18n/server";
import { aiClosed } from "@/lib/tenant/approval";

export const dynamic = "force-dynamic";

// A message to the crew on the Flow screen. Lead, Visual, Producer and Brand Guardian answer with proposals that
// show dashed on the canvas until the person adds or drops them; nothing runs and no connector is called here.

const Body = z.object({ text: z.string().trim().min(1).max(4000) });

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const closed = await aiClosed();
  if (closed) return closed;
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member" }, { status: 403 });
  try {
    const flow = await ensureFlow(d, guard.campaign, me);
    const hub = hubAs(guard.session.token);
    const { store } = await crewRuntimeFor(d, guard.campaign, hub);
    const { t } = await serverPrefs();
    const out = await askFlowCrew(d, guard.campaign, flow, { session: guard.session, memberId: me, hub }, store as never, parsed.data.text, t);
    return NextResponse.json(out);
  } catch (x) {
    return flowError(x);
  }
}
