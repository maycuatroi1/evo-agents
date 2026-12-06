import "server-only";

import { notFound } from "next/navigation";

import { getQueryClient } from "@/lib/api/prefetch";
import { serverApi } from "@/lib/api/server";

import { type Branding, brandingQuery, type FeatureId, featureOn, featuresQuery } from "./hub-settings";

export async function serverBranding(): Promise<Branding | null> {
  try {
    const api = await serverApi();
    return await getQueryClient().fetchQuery(brandingQuery(() => api));
  } catch {
    return null;
  }
}

export async function requireFeature(id: FeatureId, project?: string): Promise<void> {
  let on = true;
  try {
    const api = await serverApi();
    on = featureOn(await getQueryClient().fetchQuery(featuresQuery(() => api)), id, project);
  } catch {
    return;
  }
  if (!on) notFound();
}
