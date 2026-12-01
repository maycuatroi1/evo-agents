import { dehydrate } from "@tanstack/react-query";
import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { machinesQuery, workersQuery } from "@/components/workers/queries";
import { WorkersPage } from "@/components/workers/workers-page";
import { HydrationBoundary } from "@/lib/api/hydration-boundary";
import { getQueryClient, prefetch } from "@/lib/api/prefetch";
import { serverApi } from "@/lib/api/server";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("workers");
  return { title: t("title") };
}

/**
 * The visitor's machines and workers (every one for a hub admin), refreshed in the browser every 10 seconds. The
 * machines are read alongside the workers, so the Machines view opens without a second round trip.
 */
export default async function WorkersRoute() {
  const api = await serverApi();
  const client = getQueryClient();
  const [error] = await Promise.all([prefetch(client, workersQuery(() => api)), prefetch(client, machinesQuery(() => api))]);
  return (
    <HydrationBoundary state={dehydrate(client)}>
      <WorkersPage initialError={error} />
    </HydrationBoundary>
  );
}
