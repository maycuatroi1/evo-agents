import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { crewRuntimeFor } from "@/lib/crew/campaign";
import { CrewError } from "@/lib/crew/runtime";
import { CREW_ROLES } from "@/lib/crew/roles";
import { guardCampaign } from "@/lib/guard";
import { HubError } from "@/lib/hub";
import { hubAs } from "@/lib/hub-as";
import { aiClosed } from "@/lib/tenant/approval";

// A message from the person to one agent of the crew, the Lead by default: it goes into the thread at once, and to
// the agent's hub run when the hub lets it take one, or into the prompt of the agent's next task.
const Body = z.object({ text: z.string().trim().min(1).max(4000), to: z.enum(CREW_ROLES).default("lead") });

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const closed = await aiClosed();
  if (closed) return closed;
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  if (!guard.campaign.hubProject) return NextResponse.json({ error: "this space has no hub project" }, { status: 409 });
  const { threadId, runtime } = await crewRuntimeFor(db(), guard.campaign, hubAs(guard.session.token));
  try {
    const out = await runtime.message({ to: parsed.data.to, from: guard.session.login, text: parsed.data.text });
    return NextResponse.json({ threadId, ...out }, { status: 201 });
  } catch (e) {
    if (e instanceof CrewError) return NextResponse.json({ error: e.message }, { status: e.status });
    // The DLP inspection could not be made: the message is not sent unread.
    if (e instanceof HubError) return NextResponse.json({ error: e.message }, { status: 502 });
    throw e;
  }
}
