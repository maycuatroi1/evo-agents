import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { snapshotOf } from "@/lib/agui/store";
import { crewRuntimeFor } from "@/lib/crew/campaign";
import { guardCampaign } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";

export const dynamic = "force-dynamic";

// The campaign's thread: its id, the seq it stands at, the crew's state and the messages so far. The thread is made
// on first use, with the Lead's plan of the campaign's SOP.
export async function GET(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "viewer");
  if (!guard.ok) return guard.response;
  const { threadId } = await crewRuntimeFor(db(), guard.campaign, hubAs(guard.session.token));
  const snap = await snapshotOf(db(), threadId);
  return NextResponse.json({ threadId, seq: snap.seq, state: snap.state, messages: snap.messages });
}
