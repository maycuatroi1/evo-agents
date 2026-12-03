import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { crewRuntimeFor } from "@/lib/crew/campaign";
import { CrewError } from "@/lib/crew/runtime";
import { guardCampaign } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";
import { rememberDriver } from "@/lib/crew/driver";
import { displayName, recordSafely, type DeskStore } from "@/lib/thread/record";
import { aiClosed } from "@/lib/tenant/approval";

// A run of the campaign's crew, as AG-UI's RunAgentInput asks for one: `resume` answers the interrupts the last run
// ended with (an angle under the mark, a prompt the DLP policy blocked, the final approval). The run's events go to
// the thread's stream; this answers the run id and the crew's status once the ready tasks are dispatched.
const Body = z.object({
  threadId: z.string().optional(),
  runId: z.string().trim().min(1).max(100).optional(),
  resume: z
    .array(z.object({ interruptId: z.string().min(1).max(200), status: z.enum(["resolved", "cancelled"]), payload: z.unknown().optional() }))
    .max(50)
    .optional(),
});

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const closed = await aiClosed();
  if (closed) return closed;
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  if (!guard.campaign.hubProject) {
    return NextResponse.json({ error: "this space has no hub project, so the crew cannot run" }, { status: 409 });
  }
  const { threadId, runtime, store } = await crewRuntimeFor(db(), guard.campaign, hubAs(guard.session.token));
  if (parsed.data.threadId && parsed.data.threadId !== threadId) return NextResponse.json({ error: "not this campaign's thread" }, { status: 400 });
  try {
    const out = await runtime.start({ runId: parsed.data.runId, resume: parsed.data.resume, by: guard.session.login });
    // The server goes on with the crew as this person while nobody watches the thread (src/lib/crew/driver.ts).
    await rememberDriver(db(), threadId, guard.session);
    // Who started the run is who let the crew's prompts out: the provenance of what its tasks make.
    const by = await displayName(db(), guard.session.login);
    await recordSafely(async () => store as unknown as DeskStore, (_cur, desk) => {
      desk.runsBy = Object.fromEntries([...Object.entries(desk.runsBy), [out.runId, by]].slice(-20));
      return [];
    });
    return NextResponse.json({ threadId, ...out });
  } catch (e) {
    if (e instanceof CrewError) return NextResponse.json({ error: e.message }, { status: e.status });
    throw e;
  }
}
