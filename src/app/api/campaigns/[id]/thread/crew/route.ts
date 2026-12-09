import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { crewRuntimeFor } from "@/lib/crew/campaign";
import { CrewError } from "@/lib/crew/runtime";
import { guardCampaign } from "@/lib/guard";
import { forgetDriver, rememberDriver } from "@/lib/crew/driver";
import { hubAs } from "@/lib/hub-as";
import { aiClosed } from "@/lib/tenant/approval";

// The whole crew at once: `stop` cancels every hub run it has going and ends the run; `resume` starts the stopped
// tasks again in a new run; `sync` reads the hub's runs now; `ask_first` turns on or off the confirmation each task
// waits for before its model call.
const Body = z.union([z.object({ action: z.enum(["stop", "resume", "sync"]) }), z.object({ action: z.literal("ask_first"), on: z.boolean() })]);

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const closed = await aiClosed();
  if (closed) return closed;
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  if (!guard.campaign.hubProject) return NextResponse.json({ error: "this space has no hub project" }, { status: 409 });
  const { threadId, runtime, store } = await crewRuntimeFor(db(), guard.campaign, hubAs(guard.session.token));
  try {
    if (parsed.data.action === "stop") {
      const out = await runtime.stop();
      await forgetDriver(db(), threadId);
      return NextResponse.json({ threadId, ...out });
    }
    if (parsed.data.action === "ask_first") return NextResponse.json({ threadId, ...(await runtime.setAskFirst(parsed.data.on)) });
    if (parsed.data.action === "resume") {
      const out = await runtime.resume(guard.session.login);
      await rememberDriver(db(), threadId, guard.session);
      return NextResponse.json({ threadId, ...out });
    }
    await runtime.sync();
    return NextResponse.json({ threadId, status: (await store.read()).state.crew.status });
  } catch (e) {
    if (e instanceof CrewError) return NextResponse.json({ error: e.message }, { status: e.status });
    throw e;
  }
}
