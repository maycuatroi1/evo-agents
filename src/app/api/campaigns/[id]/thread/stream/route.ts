import { db } from "@/db/client";
import { notifier } from "@/lib/agui/notify";
import { resumeAfter, SSE_HEADERS, threadStream } from "@/lib/agui/sse";
import { crewRuntimeFor, syncIfDue } from "@/lib/crew/campaign";
import { guardCampaign } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";
import { currentOrg } from "@/lib/tenant/request";

export const dynamic = "force-dynamic";

// The campaign thread's AG-UI events as Server-Sent Events, each with its seq as id: a reconnection with
// Last-Event-ID (or `?after=`) gets exactly the events after it, from the stored log, whichever replica it reaches.
// While someone watches, the hub's runs of the crew are read as the viewer, one replica at a time.
export async function GET(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "viewer");
  if (!guard.ok) return guard.response;
  const { threadId, runtime } = await crewRuntimeFor(db(), guard.campaign, hubAs(guard.session.token));
  const org = await currentOrg();
  const watcher = guard.role !== "viewer" && guard.campaign.hubProject;
  const body = threadStream({
    db: db(),
    notifier: notifier(org),
    threadId,
    after: resumeAfter(req),
    signal: req.signal,
    // A viewer reads the thread; a member's stream also reads the hub's runs, as that member.
    tick: watcher ? () => syncIfDue(db(), threadId, runtime) : undefined,
  });
  return new Response(body, { headers: SSE_HEADERS });
}
