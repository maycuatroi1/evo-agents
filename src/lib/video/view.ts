import { NextResponse } from "next/server";
import { eq } from "drizzle-orm";
import type { Db } from "@/db/client";
import { spaces } from "@/db/schema";
import { snapshotOf, threadOf } from "../agui/store";
import { SPACE_LEVEL } from "../connectors/registry";
import { verdictFor, type ConnectorStore } from "../connectors/service";
import { pgConnectorStore } from "../connectors/store";
import { loadBrain } from "../brain/store";
import { scanBanned } from "../brain/check";
import type { Campaign } from "../create/store";
import { HubError } from "../hub";
import { RenderUnavailable, rendersOf, type RenderClient } from "../render/jobs";
import { connectorsOf, VIDEO_SLOTS, type MediaCapability } from "./agent";
import { settleCut } from "./jobs";
import { cutOf, pinsOf } from "./store";
import { findPlaceholders } from "./review";
import { videoChat } from "./thread";
import { TimelineError, emptyTimeline, readTimeline } from "./timeline";

// What the Video screen reads in one request: the cut (with the provider jobs it waited on filled in once they
// settled), its pins, the crew's chat on it, the exports, the registry's video and voice connectors with the mode the
// gate gives each for this space now, and the captions the brand brain flags.

export type CaptionFlag = { term: string; reason: string | null };

export interface VideoConnectorView {
  id: string;
  label: string;
  capability: MediaCapability;
  model: string;
  /** sandbox without a key, live with one and approved, refused when the gate says no (and why). */
  mode: "sandbox" | "live" | "refused";
  reason: string | null;
}

/** Each video and voice connector of the registry as the gate would take a call of the space on it now, under the
 * route of its task (ceiling and cap). */
export async function videoConnectors(store: ConnectorStore, spaceId: string, now = new Date()): Promise<VideoConnectorView[]> {
  const out: VideoConnectorView[] = [];
  for (const capability of ["video", "voice"] as const) {
    const route = await store.route(VIDEO_SLOTS[capability]);
    for (const c of connectorsOf(capability)) {
      const v = await verdictFor(store, { connector: c.id, model: c.model }, { spaceId, level: SPACE_LEVEL, prompt: "" }, route, now);
      out.push({ id: c.id, label: c.label, capability, model: c.model, mode: v.ok ? v.mode : "refused", reason: v.ok ? null : v.message });
    }
  }
  return out;
}

export async function videoView(db: Db, campaign: Campaign, client: RenderClient | null, store: ConnectorStore = pgConnectorStore(db)) {
  const found = await cutOf(db, campaign.id);
  const cut = found ? await settleCut(db, found) : null;
  const timeline = cut ? readTimeline(cut.timeline) : emptyTimeline();
  const thread = await threadOf(db, campaign.id);
  const [pins, renders, chat, brain, connectors] = await Promise.all([
    cut ? pinsOf(db, cut.id) : [],
    cut ? rendersOf(db, cut.id, client) : [],
    thread ? snapshotOf(db, thread.id).then((s) => videoChat(s.messages)) : [],
    db
      .select({ id: spaces.id, name: spaces.name })
      .from(spaces)
      .where(eq(spaces.id, campaign.spaceId))
      .then(([s]) => (s ? loadBrain(db, s) : null)),
    videoConnectors(store, campaign.spaceId),
  ]);
  const flags: Record<string, CaptionFlag[]> = {};
  for (const s of timeline.shots) {
    const hits = [
      ...(brain ? scanBanned(s.caption, brain.banned).map((h) => ({ term: h.term, reason: h.reason })) : []),
      ...findPlaceholders(s.caption).map((p) => ({ term: p, reason: "placeholder left in the subtitle" })),
    ];
    if (hits.length) flags[s.id] = hits;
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
    connectors,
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
