import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { crewRuntimeFor } from "@/lib/crew/campaign";
import { CrewError } from "@/lib/crew/runtime";
import { guardCampaign } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";

// The whole crew at once: `stop` cancels every hub run it has going and ends the run; `resume` starts the stopped
// tasks again in a new run; `sync` reads the hub's runs now.
const Body = z.object({ action: z.enum(["stop", "resume", "sync"]) });

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  if (!guard.campaign.hubProject) return NextResponse.json({ error: "this space has no hub project" }, { status: 409 });
  const { threadId, runtime, store } = await crewRuntimeFor(db(), guard.campaign, hubAs(guard.session.token));
  try {
    if (parsed.data.action === "stop") return NextResponse.json({ threadId, ...(await runtime.stop()) });
    if (parsed.data.action === "resume") return NextResponse.json({ threadId, ...(await runtime.resume()) });
    await runtime.sync();
    return NextResponse.json({ threadId, status: (await store.read()).state.crew.status });
  } catch (e) {
    if (e instanceof CrewError) return NextResponse.json({ error: e.message }, { status: e.status });
    throw e;
  }
}
