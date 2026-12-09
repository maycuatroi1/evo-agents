import { and, asc, eq } from "drizzle-orm";
import type { Db } from "@/db/client";
import { assets, videoCuts, videoPins } from "@/db/schema";
import { unusableAssets } from "../assets/store";
import { TimelineError, currentVersion, layout, placedVoice, timecode, type PlacedRights, type Timeline } from "./timeline";

// The campaign's video cut in review: an exported MP4 becomes a version of the "video" format in the campaign thread,
// so the gates and the sign-off chain read it like any other format. Its subtitles and voice-over are the version's
// body (the banned, DLP and placeholder checks read them), the cut's open pins count in the proofing gate, and no
// shot or music whose usage rights ran out reaches the timeline, an export or a version.

export const VIDEO_FORMAT = "video";
/** The channel a cut's assets must be licensed for. */
export const VIDEO_CHANNEL = "video";

const PLACEHOLDERS = [/\[[A-Z][A-Z0-9_]*\]/g, /\{\{[^{}\n]{1,60}\}\}/g, /<<[^<>\n]{1,60}>>/g, /\b(?:TBD|TODO|XXX)\b/g, /lorem ipsum/gi];

/** The placeholders left in a text, each once, in the order they appear: [RATE_24M], {{name}}, <<price>>, TBD. */
export function findPlaceholders(text: string): string[] {
  const hits: { at: number; token: string }[] = [];
  for (const re of PLACEHOLDERS) for (const m of text.matchAll(re)) hits.push({ at: m.index, token: m[0] });
  return [...new Set(hits.sort((a, b) => a.at - b.at).map((h) => h.token))];
}

/** The subtitles and the voice-over of a cut as one text, each line with its time: the body of the cut's version. */
export function subtitleBody(t: Timeline): string {
  const subs = layout(t)
    .filter((s) => s.caption.trim())
    .map((s) => `${timecode(s.startMs)}-${timecode(s.endMs)} ${s.caption.trim()}`);
  const vo = placedVoice(t)
    .filter((v) => v.text.trim())
    .map((v) => `VO ${timecode(v.startMs)} ${v.text.trim()}`);
  return [...subs, ...vo].join("\n");
}

export interface CutAsset {
  assetId: string;
  /** "shot 2 (Title)" or "music". */
  where: string;
}

/** The library assets the cut plays: the live version of each shot and the music bed. */
export function cutAssets(t: Timeline): CutAsset[] {
  const out: CutAsset[] = layout(t).flatMap((s) => {
    const m = currentVersion(s).media;
    return m.kind === "asset" ? [{ assetId: m.assetId, where: `shot ${s.index + 1} (${s.title})` }] : [];
  });
  if (t.music.media?.kind === "asset") out.push({ assetId: t.music.media.assetId, where: "music" });
  return out;
}

/** Refuses a cut that plays an asset among `unusable`, naming where it plays and why. */
export function refuseUnusable(t: Timeline, unusable: readonly { id: string; reason: string }[]): void {
  if (!unusable.length) return;
  const why = new Map(unusable.map((u) => [u.id, u.reason]));
  const lines = cutAssets(t)
    .filter((a) => why.has(a.assetId))
    .map((a) => `${a.where}: ${why.get(a.assetId)}`);
  if (lines.length) throw new TimelineError(422, `the cut plays assets it may not use: ${lines.join("; ")}`);
}

/** Refuses a cut of `spaceId` whose shots or music may not go out on video now. */
export async function checkCutRights(db: Db, spaceId: string, t: Timeline, now = new Date()): Promise<void> {
  const ids = cutAssets(t).map((a) => a.assetId);
  refuseUnusable(t, await unusableAssets(db, spaceId, ids, now, { channel: VIDEO_CHANNEL }));
}

export type LibraryUse = "clip" | "music";

/** A ready asset of the space to place on the timeline, with the usage rights it carries; refused when it is not a
 * clip or still (a track for the music), or its rights do not let it go out on video. */
export async function libraryPlacement(db: Db, spaceId: string, assetId: string, use: LibraryUse, now = new Date()): Promise<{ name: string; rights: PlacedRights }> {
  const [a] = await db
    .select({ name: assets.name, type: assets.contentType, licence: assets.licence, expiresAt: assets.rightsExpiresAt, channels: assets.channels, regions: assets.regions })
    .from(assets)
    .where(and(eq(assets.id, assetId), eq(assets.spaceId, spaceId), eq(assets.status, "ready")));
  const fits = use === "music" ? /^audio\//.test(a?.type ?? "") : /^(image|video)\//.test(a?.type ?? "");
  if (!a || !fits) throw new TimelineError(404, use === "music" ? "no audio track of this space by that id" : "no image or clip of this space by that id");
  const [refused] = await unusableAssets(db, spaceId, [assetId], now, { channel: VIDEO_CHANNEL });
  if (refused) throw new TimelineError(422, refused.reason);
  return {
    name: a.name,
    rights: { licence: a.licence, expiresAt: a.expiresAt ? a.expiresAt.toISOString() : null, channels: a.channels, regions: a.regions },
  };
}

/** The open pins of the campaign's cut, in time order. */
export async function openVideoPins(db: Db, campaignId: string): Promise<{ timeMs: number; body: string }[]> {
  return db
    .select({ timeMs: videoPins.timeMs, body: videoPins.body })
    .from(videoPins)
    .innerJoin(videoCuts, eq(videoCuts.id, videoPins.cutId))
    .where(and(eq(videoCuts.campaignId, campaignId), eq(videoPins.resolved, false)))
    .orderBy(asc(videoPins.timeMs));
}
