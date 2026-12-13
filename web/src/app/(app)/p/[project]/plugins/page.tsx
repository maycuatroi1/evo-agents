import { dehydrate } from "@tanstack/react-query";
import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { MarketDiscover } from "@/components/market/market-page";
import { marketQuery } from "@/components/market/queries";
import { ProjectPluginsPage } from "@/components/plugins/project-plugins-page";
import { NotFoundState } from "@/components/states/states";
import { HydrationBoundary } from "@/lib/api/hydration-boundary";
import { getQueryClient, prefetch } from "@/lib/api/prefetch";
import { serverApi } from "@/lib/api/server";
import { projectPluginsQuery } from "@/lib/plugin-queries";
import { PROJECT_NAME } from "@/lib/queries";

type Props = { params: Promise<{ project: string }>; searchParams: Promise<{ tab?: string | string[] }> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const t = await getTranslations("plugins.project");
  return { title: t("metaTitle", { project: decodeURIComponent((await params).project) }) };
}

export default async function ProjectPluginsRoute({ params, searchParams }: Props) {
  const project = decodeURIComponent((await params).project);
  if (!PROJECT_NAME.test(project)) {
    const t = await getTranslations("states");
    return <NotFoundState title={t("projectNotFoundTitle", { name: project })} description={t("projectNotFoundDescription")} />;
  }
  const api = await serverApi();
  const client = getQueryClient();
  const discover = (await searchParams).tab === "discover";
  const [error, discoverError] = await Promise.all([
    prefetch(client, projectPluginsQuery(() => api, project)),
    discover ? prefetch(client, marketQuery(() => api, project)) : null,
  ]);
  return (
    <HydrationBoundary state={dehydrate(client)}>
      <ProjectPluginsPage project={project} initialError={error} discover={<MarketDiscover project={project} initialError={discoverError} />} />
    </HydrationBoundary>
  );
}
