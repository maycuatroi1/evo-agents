import { dehydrate } from "@tanstack/react-query";
import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { MachinePage } from "@/components/workers/machine-page";
import { machineQuery } from "@/components/workers/queries";
import { HydrationBoundary } from "@/lib/api/hydration-boundary";
import { getQueryClient, prefetch } from "@/lib/api/prefetch";
import { serverApi } from "@/lib/api/server";
import { readRange } from "@/lib/machine-page";

type Props = { params: Promise<{ key: string }>; searchParams: Promise<Record<string, string | string[] | undefined>> };

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("workers.machine");
  return { title: t("title") };
}

/**
 * One machine (web/DESIGN.md, Machine page), refreshed in the browser every 10 seconds: a machine none of the visitor's
 * listed workers runs on is not found, the same as a key the hub never saw.
 */
export default async function MachineRoute({ params, searchParams }: Props) {
  const key = decodeURIComponent((await params).key);
  const query = await searchParams;
  const range = readRange({ get: (name) => (typeof query[name] === "string" ? query[name] : null) });
  const api = await serverApi();
  const client = getQueryClient();
  const error = await prefetch(client, machineQuery(() => api, key, range));
  return (
    <HydrationBoundary state={dehydrate(client)}>
      <MachinePage machineKey={key} initialError={error} />
    </HydrationBoundary>
  );
}
