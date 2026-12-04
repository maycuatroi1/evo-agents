import { dehydrate } from "@tanstack/react-query";
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getTranslations } from "next-intl/server";

import { srsDocumentsQuery } from "@/components/srs/api";
import { ConflictsPage } from "@/components/srs/conflicts-page";
import { HydrationBoundary } from "@/lib/api/hydration-boundary";
import { getQueryClient, prefetch } from "@/lib/api/prefetch";
import { serverApi } from "@/lib/api/server";
import { requirePlugin } from "@/lib/plugins-server";
import { PROJECT_NAME } from "@/lib/queries";

import { pageTitle } from "../route-params";

type Props = { params: Promise<{ project: string }> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const t = await getTranslations("srs.meta");
  return { title: t("conflicts", { project: decodeURIComponent((await params).project) }) };
}

/** The conflicts @ba found in the SRS documents of a project that enabled the core plugin srs, document by document. */
export default async function SrsConflictsRoute({ params }: Props) {
  const project = decodeURIComponent((await params).project);
  if (!PROJECT_NAME.test(project)) notFound();
  const plugin = await requirePlugin("srs", project, "conflicts");
  const api = await serverApi();
  const client = getQueryClient();
  const error = await prefetch(client, srsDocumentsQuery(() => api, project));
  return (
    <HydrationBoundary state={dehydrate(client)}>
      <ConflictsPage project={project} title={pageTitle(plugin, "conflicts", "SRS conflicts")} initialError={error} />
    </HydrationBoundary>
  );
}
