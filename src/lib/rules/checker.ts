import { and, eq } from "drizzle-orm";
import type { Db } from "@/db/client";
import { assets } from "@/db/schema";
import { serviceDeps } from "../connectors/jobs";
import { bucket } from "../dam/bucket";
import { presignDownload } from "../dam/s3";
import type { HubCall } from "../dlp";
import { governedImageChecker, type ImageChecker } from "./store";

/** The image checks of a space's brand rules as governed calls: the image model the key visual route picked, as Brand
 * Guardian's task, with a short-lived link to the version's image. */
export async function brandImageChecker(db: Db, space: { spaceId: string; hubProject: string | null }, hub: HubCall | null, login: string, memberId: string): Promise<ImageChecker> {
  const deps = serviceDeps(db, bucket, hub);
  const target = (await deps.store.route("visual.key_visual")).primary;
  return governedImageChecker(deps, {
    spaceId: space.spaceId,
    hubProject: space.hubProject,
    login,
    memberId,
    target,
    imageUrl: async (assetId) => {
      const [a] = await db.select({ key: assets.objectKey }).from(assets).where(and(eq(assets.id, assetId), eq(assets.spaceId, space.spaceId)));
      return a ? presignDownload(bucket(), a.key) : null;
    },
  });
}
