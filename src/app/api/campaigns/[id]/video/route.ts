import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { memberId } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";
import { configuredClient } from "@/lib/render/jobs";
import { changeCut, ensureCut } from "@/lib/video/store";
import { ASPECTS, editShot, moveShot, removeShot, setMusic, pickVersion } from "@/lib/video/timeline";
import { videoError, videoView } from "@/lib/video/view";

export const dynamic = "force-dynamic";

// The Video screen's cut: GET reads all of it; PATCH makes an edit that calls no connector (aspect, caption, title,
// which version is on the timeline, order, removal, music levels). The crew's work goes through ./chat.

export async function GET(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "viewer");
  if (!guard.ok) return guard.response;
  const view = await videoView(db(), guard.campaign, configuredClient());
  return NextResponse.json({ ...view, canEdit: guard.role !== "viewer" }, { headers: { "Cache-Control": "no-store" } });
}

const ShotId = z.string().min(1).max(60);
const Edit = z.discriminatedUnion("op", [
  z.object({ op: z.literal("aspect"), aspect: z.enum(ASPECTS) }),
  z.object({ op: z.literal("caption"), shotId: ShotId, caption: z.string().max(500) }),
  z.object({ op: z.literal("title"), shotId: ShotId, title: z.string().trim().min(1).max(120) }),
  z.object({ op: z.literal("use"), shotId: ShotId, n: z.number().int().min(1) }),
  z.object({ op: z.literal("remove"), shotId: ShotId }),
  z.object({ op: z.literal("move"), shotId: ShotId, to: z.number().int().min(0).max(100) }),
  z.object({
    op: z.literal("music"),
    gainDb: z.number().min(-30).max(6).optional(),
    duckDb: z.number().min(-30).max(0).optional(),
    rampMs: z.number().int().min(0).max(2000).optional(),
    assetId: z.string().uuid().nullable().optional(),
    name: z.string().max(200).optional(),
  }),
]);

export async function PATCH(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardCampaign(req, (await ctx.params).id, "member");
  if (!guard.ok) return guard.response;
  const parsed = Edit.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const me = await memberId(d, guard.session.login);
  if (!me) return NextResponse.json({ error: "not a member" }, { status: 403 });
  const cut = await ensureCut(d, guard.campaign, me);
  const e = parsed.data;
  try {
    const next = await changeCut(d, cut.id, (t) => {
      switch (e.op) {
        case "aspect":
          return { aspect: e.aspect };
        case "caption":
          return { timeline: editShot(t, e.shotId, { caption: e.caption }) };
        case "title":
          return { timeline: editShot(t, e.shotId, { title: e.title }) };
        case "use":
          return { timeline: pickVersion(t, e.shotId, e.n) };
        case "remove":
          return { timeline: removeShot(t, e.shotId) };
        case "move":
          return { timeline: moveShot(t, e.shotId, e.to) };
        case "music": {
          const media = e.assetId === undefined ? undefined : e.assetId === null ? null : { kind: "asset" as const, assetId: e.assetId };
          return {
            timeline: setMusic(t, {
              ...(e.gainDb !== undefined ? { gainDb: e.gainDb } : {}),
              ...(e.duckDb !== undefined ? { duckDb: e.duckDb } : {}),
              ...(e.rampMs !== undefined ? { rampMs: e.rampMs } : {}),
              ...(media !== undefined ? { media } : {}),
              ...(e.name !== undefined ? { name: e.name } : {}),
            }),
          };
        }
      }
    });
    return NextResponse.json({ revision: next.revision });
  } catch (x) {
    return videoError(x);
  }
}
