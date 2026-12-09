import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { memberId } from "@/lib/create/store";
import { guardCampaign } from "@/lib/guard";
import { configuredClient } from "@/lib/render/jobs";
import { libraryPlacement, type LibraryUse } from "@/lib/video/review";
import { changeCut, ensureCut } from "@/lib/video/store";
import { ASPECTS, DEFAULT_SHOT_MS, MAX_SHOT_MS, MIN_SHOT_MS, addShot, editShot, moveShot, removeShot, setMusic, pickVersion } from "@/lib/video/timeline";
import { videoError, videoView } from "@/lib/video/view";

export const dynamic = "force-dynamic";

// The Video screen's cut: GET reads all of it; PATCH makes an edit that calls no connector (aspect, caption, title,
// which version is on the timeline, order, removal, music levels). The crew's work goes through ./chat. A clip or a
// track from the library comes with its usage rights, and one whose rights do not cover video now is refused.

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
  // An image or clip of the space's library on the timeline as a shot of its own (a still holds for its length).
  z.object({
    op: z.literal("place"),
    assetId: z.string().uuid(),
    title: z.string().trim().min(1).max(120),
    caption: z.string().max(500).default(""),
    durationMs: z.number().int().min(MIN_SHOT_MS).max(MAX_SHOT_MS).default(DEFAULT_SHOT_MS),
    at: z.number().int().min(0).max(100).optional(),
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
  const use: LibraryUse | null = e.op === "place" ? "clip" : e.op === "music" && e.assetId ? "music" : null;
  try {
    const placed = use && "assetId" in e && e.assetId ? await libraryPlacement(d, guard.campaign.spaceId, e.assetId, use) : null;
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
        case "place":
          return {
            timeline: addShot(t, {
              id: crypto.randomUUID(),
              title: e.title,
              caption: e.caption,
              brief: e.title,
              at: e.at,
              version: {
                n: 1,
                op: "asset",
                agent: "producer",
                connector: "library",
                mode: "live",
                prompt: "",
                media: { kind: "asset", assetId: e.assetId },
                durationMs: e.durationMs,
                findings: [],
                ...(placed ? { rights: placed.rights } : {}),
                at: new Date().toISOString(),
              },
            }),
          };
        case "music": {
          const media = e.assetId === undefined ? undefined : e.assetId === null ? null : { kind: "asset" as const, assetId: e.assetId };
          return {
            timeline: setMusic(t, {
              ...(e.gainDb !== undefined ? { gainDb: e.gainDb } : {}),
              ...(e.duckDb !== undefined ? { duckDb: e.duckDb } : {}),
              ...(e.rampMs !== undefined ? { rampMs: e.rampMs } : {}),
              ...(media !== undefined ? { media, rights: placed?.rights } : {}),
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
