import { and, eq } from "drizzle-orm";
import type { Db } from "@/db/client";
import { isUniqueViolation } from "@/db/errors";
import { assets, deliverableVersions } from "@/db/schema";
import { deskStoreFor } from "../thread/campaign";
import { displayName, recordSafely, versionEvents } from "../thread/record";
import { gateOf, type FormatKey } from "./flow";
import { nextVersion } from "./proofing";
import { angleState, memberId, versionsOf, type Campaign } from "./store";
import { settleStatus } from "../review/store";
import { releaseGaps, unusableAssets } from "../assets/store";

// A new version of a deliverable, from the artboard or from a Flow output: the Execute gate holds, the asset is a
// ready one of the campaign's space whose usage rights hold, the number is the next one, the sign-off opens a new round and the thread says so.

export interface VersionFields {
  /** A format of the SOP, or "video": an exported cut of the Video screen (src/lib/video/submit.ts). */
  format: FormatKey | "video";
  body?: string;
  assetId?: string;
  note?: string;
}

export type VersionMade =
  | { ok: true; row: { id: string; version: number }; status: Awaited<ReturnType<typeof settleStatus>> }
  | { ok: false; status: number; error: string; code?: "rights_expired" | "model_release_missing" };

export async function createVersion(d: Db, campaign: Campaign, session: { login: string; token: string }, fields: VersionFields, from: string | null = null): Promise<VersionMade> {
  const angle = await angleState(d, campaign.id);
  const gate = gateOf("execute", angle.total, angle.approved);
  if (gate.locked) return { ok: false, status: 423, error: gate.reason };
  const me = await memberId(d, session.login);
  if (!me) return { ok: false, status: 403, error: "unknown member" };
  if (fields.assetId) {
    const [asset] = await d
      .select({ id: assets.id })
      .from(assets)
      .where(and(eq(assets.id, fields.assetId), eq(assets.spaceId, campaign.spaceId), eq(assets.status, "ready")));
    if (!asset) return { ok: false, status: 404, error: "no such asset in this space" };
    // An asset whose usage rights ran out makes no new version.
    const [unusable] = await unusableAssets(d, campaign.spaceId, [asset.id]);
    if (unusable) return { ok: false, status: 422, error: unusable.reason, code: "rights_expired" };
    // An image of people enters a new version only with the model release on file.
    const [unreleased] = await releaseGaps(d, campaign.spaceId, [asset.id]);
    if (unreleased) return { ok: false, status: 422, error: unreleased.reason, code: "model_release_missing" };
  }
  // Two saves at once may pick the same number: the unique index refuses the second, which tries once more.
  for (let attempt = 0; ; attempt++) {
    const version = nextVersion(await versionsOf(d, campaign.id));
    try {
      const [row] = await d
        .insert(deliverableVersions)
        .values({ campaignId: campaign.id, version, createdBy: me, ...fields })
        .returning({ id: deliverableVersions.id, version: deliverableVersions.version });
      // A new live version opens a new round of the sign-off: an approved or returned campaign is in review again.
      const status = await settleStatus(d, campaign);
      const by = await displayName(d, session.login);
      await recordSafely(deskStoreFor(d, campaign, session.token), (cur, desk) => versionEvents(cur, desk, { id: row!.id, version: row!.version, format: fields.format, from, by }));
      return { ok: true, row: row!, status };
    } catch (e) {
      if (attempt > 0 || !isUniqueViolation(e)) throw e;
    }
  }
}
