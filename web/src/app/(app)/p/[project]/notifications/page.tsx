import { dehydrate } from "@tanstack/react-query";
import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { NotificationDefaultsPage } from "@/components/notifications/defaults-page";
import { NotFoundState } from "@/components/states/states";
import { HydrationBoundary } from "@/lib/api/hydration-boundary";
import { getQueryClient, prefetch } from "@/lib/api/prefetch";
import { serverApi } from "@/lib/api/server";
import { notificationDefaultsQuery } from "@/lib/notification-queries";
import { PROJECT_NAME } from "@/lib/queries";

type Props = { params: Promise<{ project: string }> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const t = await getTranslations("notificationDefaults");
  return { title: t("meta", { project: decodeURIComponent((await params).project) }) };
}

/** The tiers a project's members get on each chat channel until they choose one, read on the server. */
export default async function ProjectNotificationDefaultsPage({ params }: Props) {
  const project = decodeURIComponent((await params).project);
  const t = await getTranslations("states");
  if (!PROJECT_NAME.test(project)) {
    return <NotFoundState title={t("projectNotFoundTitle", { name: project })} description={t("projectNotFoundDescription")} />;
  }
  const api = await serverApi();
  const client = getQueryClient();
  const error = await prefetch(client, notificationDefaultsQuery(() => api, project));
  return (
    <HydrationBoundary state={dehydrate(client)}>
      <NotificationDefaultsPage project={project} initialError={error} />
    </HydrationBoundary>
  );
}
