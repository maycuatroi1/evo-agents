import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { memberId } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";
import { configuredClient, enqueueRender } from "@/lib/render/jobs";
import { settleCut } from "@/lib/video/jobs";
import { cutOf, isAspect } from "@/lib/video/store";
import { ASPECTS } from "@/lib/video/timeline";
import { videoError } from "@/lib/video/view";
import { refuseWithout } from "@/lib/access/guard";

export const dynamic = "force-dynamic";

// Export the cut as an MP4: the render service cuts it from presigned addresses and puts the file in the bucket,
// where it becomes a new asset of the space. 503 when the deployment runs no render service, 429 when its queue is
// full.
const Body = z.object({ aspect: z.enum(ASPECTS).optional() });

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const refused = await refuseWithout(guard.session, "video", `${guard.campaign.title}: export`);
  if (refused) return refused;
  const parsed = Body.safeParse(await req.json().catch(() => ({})));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const client = configuredClient();
  if (!client) return NextResponse.json({ error: "this deployment runs no render service" }, { status: 503 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member" }, { status: 403 });
  // The jobs that settled since the cut was last read are filled in first; a shot still generating renders as its stand-in.
  const found = await cutOf(d, guard.campaign.id);
  const cut = found ? await settleCut(d, found) : null;
  if (!cut) return NextResponse.json({ error: "the cut has no shot to export" }, { status: 422 });
  const aspect = parsed.data.aspect ?? (isAspect(cut.aspect) ? cut.aspect : "9:16");
  try {
    const id = await enqueueRender(d, {
      cut: { id: cut.id, spaceId: cut.spaceId, campaignTitle: guard.campaign.title, timeline: cut.timeline, revision: cut.revision },
      aspect,
      memberId: me,
      client,
    });
    return NextResponse.json({ id }, { status: 202 });
  } catch (x) {
    return videoError(x);
  }
}
