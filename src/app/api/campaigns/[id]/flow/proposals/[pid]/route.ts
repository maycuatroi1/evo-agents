import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { memberId } from "@/lib/create/store";
import { flowError } from "@/lib/flow/http";
import { applyOps } from "@/lib/flow/proposals";
import { changeFlow, decideProposal, ensureFlow, openProposals } from "@/lib/flow/store";
import { guardCampaign } from "@/lib/guard";

export const dynamic = "force-dynamic";

// The person's answer to a crew proposal: add puts its nodes and edges on the canvas (an edge that no longer holds
// is dropped and named), drop leaves the canvas as it is. Either way the proposal closes.

const Body = z.object({ action: z.enum(["add", "drop"]) });

export async function POST(req: Request, ctx: { params: Promise<{ id: string; pid: string }> }) {
  const { id, pid } = await ctx.params;
  const guard = await guardCampaign(req, id, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member" }, { status: 403 });
  try {
    const flow = await ensureFlow(d, guard.campaign, me);
    const open = (await openProposals(d, flow.id)).find((p) => p.id === pid);
    if (!open) return NextResponse.json({ error: "the proposal is not open" }, { status: 404 });
    if (parsed.data.action === "drop") {
      await decideProposal(d, flow.id, pid, "dropped", me);
      return NextResponse.json({ revision: flow.revision, dropped: [] });
    }
    let dropped: string[] = [];
    const next = await changeFlow(d, flow.id, (g) => {
      const out = applyOps(g, open.ops);
      dropped = out.dropped.map((e) => e.id);
      return out.graph;
    });
    await decideProposal(d, flow.id, pid, "accepted", me);
    return NextResponse.json({ revision: next.revision, dropped });
  } catch (x) {
    return flowError(x);
  }
}
