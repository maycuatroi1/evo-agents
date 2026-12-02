import { and, eq } from "drizzle-orm";
import type { Db } from "@/db/client";
import { assets } from "@/db/schema";
import { serviceDeps } from "../connectors/jobs";
import { bucket } from "../dam/bucket";
import { presignDownload } from "../dam/s3";
import type { HubCall } from "../dlp";
import { governedImageChecker, hubImageReader, type ImageAsk } from "./store";

/** The image checks of a space's brand rules: asked as governed calls that run Brand Guardian on the hub with a
 * short-lived link to the version's image, and read back from their task runs. None without a hub project: the checks
 * stay unchecked and a blocking rule holds the version. */
export function brandImageAsk(db: Db, space: { spaceId: string; spaceSlug: string; hubProject: string | null }, hub: HubCall | null, login: string, memberId: string): ImageAsk | undefined {
  if (!hub || !space.hubProject) return undefined;
  const deps = serviceDeps(db, bucket, hub);
  return {
    check: governedImageChecker(deps, {
      spaceId: space.spaceId,
      spaceSlug: space.spaceSlug,
      hubProject: space.hubProject,
      login,
      memberId,
      imageUrl: async (assetId) => {
        const [a] = await db.select({ key: assets.objectKey }).from(assets).where(and(eq(assets.id, assetId), eq(assets.spaceId, space.spaceId)));
        return a ? presignDownload(await bucket(), a.key, 3600) : null;
      },
    }),
    read: hubImageReader(hub, space.hubProject),
  };
}
