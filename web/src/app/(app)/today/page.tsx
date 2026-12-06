import { dehydrate } from "@tanstack/react-query";
import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { HomePage } from "@/components/home/home-page";
import { machinesQuery } from "@/components/workers/queries";
import { HydrationBoundary } from "@/lib/api/hydration-boundary";
import { getQueryClient, prefetch } from "@/lib/api/prefetch";
import { serverApi } from "@/lib/api/server";
import { todayQuery } from "@/lib/notification-queries";
import { overviewQuery } from "@/lib/queries";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("home");
  return { title: t("title") };
}

export default async function TodayRoute() {
  const api = await serverApi();
  const client = getQueryClient();
  const [error, , todayError] = await Promise.all([
    prefetch(client, overviewQuery(() => api)),
    prefetch(client, machinesQuery(() => api)),
    prefetch(client, todayQuery(() => api)),
  ]);
  return (
    <HydrationBoundary state={dehydrate(client)}>
      <HomePage initialError={error} todayError={todayError} />
    </HydrationBoundary>
  );
}
