import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { memberId } from "@/lib/create/store";
import { FlowGraph, validGraph } from "@/lib/flow/graph";
import { flowView } from "@/lib/flow/server";
import { changeFlow, ensureFlow } from "@/lib/flow/store";
import { flowError } from "@/lib/flow/http";
import { guardCampaign } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";

export const dynamic = "force-dynamic";

// The Flow screen's canvas: GET reads the graph, the last results, the run history with cost, the open proposals
// and the crew's chat; PATCH saves the graph the person edited, on the revision they read. Saving calls no connector.

export async function GET(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "viewer");
  if (!guard.ok) return guard.response;
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member" }, { status: 403 });
  try {
    const view = await flowView(d, guard.campaign, { session: guard.session, memberId: me, hub: hubAs(guard.session.token) });
    return NextResponse.json({ ...view, canEdit: guard.role !== "viewer" }, { headers: { "Cache-Control": "no-store" } });
  } catch (x) {
    return flowError(x);
  }
}

const Body = z.object({ revision: z.number().int().min(0), graph: FlowGraph });

export async function PATCH(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member" }, { status: 403 });
  try {
    const flow = await ensureFlow(d, guard.campaign, me);
    const { graph, dropped } = validGraph(parsed.data.graph);
    const next = await changeFlow(d, flow.id, () => graph, parsed.data.revision);
    return NextResponse.json({ revision: next.revision, dropped: dropped.map((e) => e.id) });
  } catch (x) {
    return flowError(x);
  }
}
