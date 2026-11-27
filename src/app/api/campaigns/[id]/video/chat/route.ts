import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { serviceDeps } from "@/lib/connectors/jobs";
import { crewRuntimeFor } from "@/lib/crew/campaign";
import { memberId } from "@/lib/create/store";
import { bucket } from "@/lib/dam/bucket";
import { guardCampaign } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";
import { serverPrefs } from "@/lib/i18n/server";
import { parseVideoCommand } from "@/lib/video/commands";
import { askCrew, videoCaller, type CrewRequest } from "@/lib/video/service";
import { ensureCut } from "@/lib/video/store";
import { MAX_EXTEND_MS, MAX_TOTAL_MS, readTimeline } from "@/lib/video/timeline";
import { videoError } from "@/lib/video/view";
import { refuseWithout } from "@/lib/access/guard";

export const dynamic = "force-dynamic";

// A message to the crew on the Video screen: free text ("tell the crew what to change, at which second"), read by
// parseVideoCommand, or a request the shot panel makes (regenerate, extend). Every prompt goes through the space's
// DLP policy on the hub before a connector sees it, and every call is a governed one (route, approvals, the space's
// switch, caps, sandbox without a key, the call log); the exchange is written to the campaign's thread.

const ShotId = z.string().min(1).max(60);
const Connector = z.string().min(1).max(40).optional();
const CrewOp = z.discriminatedUnion("op", [
  z.object({ op: z.literal("build"), connector: Connector }),
  z.object({ op: z.literal("generate"), brief: z.string().trim().min(1).max(2000), connector: Connector }),
  z.object({ op: z.literal("extend"), shotId: ShotId, ms: z.number().int().min(100).max(MAX_EXTEND_MS), connector: Connector }),
  z.object({ op: z.literal("replace"), shotId: ShotId, instruction: z.string().trim().min(1).max(2000), connector: Connector }),
  z.object({ op: z.literal("voice"), shotIds: z.array(ShotId).max(40).nullable(), voice: z.string().trim().min(1).max(60).optional(), connector: Connector }),
]);
const Body = z.object({
  text: z.string().max(4000).optional(),
  playheadMs: z.number().int().min(0).max(MAX_TOTAL_MS).default(0),
  request: CrewOp.optional(),
});

export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const refused = await refuseWithout(guard.session, "connector", `${guard.campaign.title}: video crew`);
  if (refused) return refused;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success || (!parsed.data.request && !parsed.data.text?.trim())) return NextResponse.json({ error: "bad request" }, { status: 400 });
  if (!guard.campaign.hubProject) return NextResponse.json({ error: "this space has no hub project: the DLP policy cannot be checked" }, { status: 409 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member" }, { status: 403 });
  const cut = await ensureCut(d, guard.campaign, me);
  const hub = hubAs(guard.session.token);
  const { store } = await crewRuntimeFor(d, guard.campaign, hub);
  const { t } = await serverPrefs();
  const request: CrewRequest = parsed.data.request ?? parseVideoCommand(parsed.data.text!, readTimeline(cut.timeline), parsed.data.playheadMs);
  try {
    const out = await askCrew(
      {
        db: d,
        campaign: guard.campaign,
        cut,
        memberId: me,
        person: guard.session.login,
        hub,
        call: videoCaller(serviceDeps(d, bucket, hub), { campaign: guard.campaign, login: guard.session.login, memberId: me }),
        thread: store as never,
        t,
      },
      { ...request, ...(parsed.data.text?.trim() ? { text: parsed.data.text } : {}) },
    );
    return NextResponse.json({ op: request.op, revision: out.cut.revision, shotId: out.shotId, blocked: out.blocked, refused: out.refused, pending: out.pending, pinId: out.pinId });
  } catch (x) {
    return videoError(x);
  }
}
