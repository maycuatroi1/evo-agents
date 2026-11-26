import { NextResponse } from "next/server";
import { eq } from "drizzle-orm";
import type { Db } from "@/db/client";
import { spaces } from "@/db/schema";
import { snapshotOf, threadOf } from "../agui/store";
import { CONNECTORS, connector } from "../ai/connectors";
import { loadBrain } from "../brain/store";
import { scanBanned } from "../brain/check";
import type { Campaign } from "../create/store";
import { HubError } from "../hub";
import { RenderUnavailable, rendersOf, type RenderClient } from "../render/jobs";
import { cutOf, pinsOf } from "./store";
import { videoChat } from "./thread";
import { TimelineError, emptyTimeline, readTimeline } from "./timeline";

// What the Video screen reads in one request: the cut, its pins, the crew's chat on it, the exports, the connectors
// as this environment runs them, and the captions the brand brain flags.

export type CaptionFlag = { term: string; reason: string | null };

export async function videoView(db: Db, campaign: Campaign, client: RenderClient | null) {
  const cut = await cutOf(db, campaign.id);
  const timeline = cut ? readTimeline(cut.timeline) : emptyTimeline();
  const thread = await threadOf(db, campaign.id);
  const [pins, renders, chat, brain] = await Promise.all([
    cut ? pinsOf(db, cut.id) : [],
    cut ? rendersOf(db, cut.id, client) : [],
    thread ? snapshotOf(db, thread.id).then((s) => videoChat(s.messages)) : [],
    db
      .select({ id: spaces.id, name: spaces.name })
      .from(spaces)
      .where(eq(spaces.id, campaign.spaceId))
      .then(([s]) => (s ? loadBrain(db, s) : null)),
  ]);
  const flags: Record<string, CaptionFlag[]> = {};
  if (brain) {
    for (const s of timeline.shots) {
      const hits = scanBanned(s.caption, brain.banned);
      if (hits.length) flags[s.id] = hits.map((h) => ({ term: h.term, reason: h.reason }));
    }
  }
  return {
    campaign: { id: campaign.id, title: campaign.title, sop: campaign.sop, space: campaign.space, hubProject: Boolean(campaign.hubProject) },
    cut: { id: cut?.id ?? null, aspect: cut?.aspect ?? "9:16", revision: cut?.revision ?? 0, timeline },
    pins,
    chat,
    renders: renders.map((r) => ({
      id: r.id,
      status: r.status,
      progress: r.progress,
      aspect: r.aspect,
      revision: r.revision,
      assetId: r.assetId,
      error: r.error,
      createdAt: r.createdAt,
    })),
    connectors: CONNECTORS.filter((c) => c.capability === "video" || c.capability === "voice").map((c) => ({
      id: c.id,
      label: c.label,
      capability: c.capability,
      mode: connector(c.id)?.mode ?? "sandbox",
    })),
    flags,
    renderReady: client !== null,
  };
}

/** A refusal of the timeline, the render service or the hub, as the screen reads it; anything else is rethrown. */
export function videoError(e: unknown): NextResponse {
  if (e instanceof TimelineError || e instanceof RenderUnavailable) return NextResponse.json({ error: e.message }, { status: e.status });
  if (e instanceof HubError) return NextResponse.json({ error: "the hub refused the DLP inspection: nothing was sent" }, { status: 502 });
  throw e;
}
