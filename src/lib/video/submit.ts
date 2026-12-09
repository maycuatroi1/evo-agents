import { and, eq } from "drizzle-orm";
import type { Db } from "@/db/client";
import { deliverableVersions, renderJobs, videoCuts } from "@/db/schema";
import type { Campaign } from "../create/store";
import { createVersion, type VersionMade } from "../create/versions";
import { VIDEO_FORMAT, checkCutRights, subtitleBody } from "./review";
import { TimelineError, readTimeline } from "./timeline";

/** A finished export of the campaign's cut sent to review as the next version of the video format. The export must be
 * of the cut as it stands, so the subtitles kept with the version are the ones burned into the MP4. */
export async function submitCut(db: Db, campaign: Campaign, session: { login: string; token: string }, renderId: string): Promise<VersionMade> {
  const [row] = await db
    .select({ job: renderJobs, cut: videoCuts })
    .from(renderJobs)
    .innerJoin(videoCuts, eq(videoCuts.id, renderJobs.cutId))
    .where(and(eq(renderJobs.id, renderId), eq(videoCuts.campaignId, campaign.id)));
  if (!row) return { ok: false, status: 404, error: "no export of this campaign's cut by that id" };
  if (row.job.status !== "done") return { ok: false, status: 409, error: "the export has not finished" };
  if (row.job.revision !== row.cut.revision) return { ok: false, status: 409, error: "the cut changed since this export: export it again" };
  const [sent] = await db
    .select({ version: deliverableVersions.version })
    .from(deliverableVersions)
    .where(and(eq(deliverableVersions.campaignId, campaign.id), eq(deliverableVersions.assetId, row.job.assetId)));
  if (sent) return { ok: false, status: 409, error: `this export is version ${sent.version} already` };
  const timeline = readTimeline(row.cut.timeline);
  try {
    await checkCutRights(db, campaign.spaceId, timeline);
  } catch (e) {
    if (e instanceof TimelineError) return { ok: false, status: e.status, error: e.message, code: "rights_expired" };
    throw e;
  }
  return createVersion(
    db,
    campaign,
    session,
    { format: VIDEO_FORMAT, assetId: row.job.assetId, body: subtitleBody(timeline), note: `MP4 ${row.job.aspect}, cut revision ${row.job.revision}` },
    `render-${row.job.id}`,
  );
}
