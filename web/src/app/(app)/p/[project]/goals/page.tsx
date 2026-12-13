import { dehydrate } from "@tanstack/react-query";
import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { GoalsPage } from "@/components/loop/goals-page";
import { queryOf, seriesFilter } from "@/components/signals/model";
import { SignalsPage } from "@/components/signals/signals-page";
import { NotFoundState } from "@/components/states/states";
import { HydrationBoundary } from "@/lib/api/hydration-boundary";
import { getQueryClient, prefetch } from "@/lib/api/prefetch";
import { serverApi } from "@/lib/api/server";
import { goalsQuery, loopGoalsQuery } from "@/lib/loop-queries";
import { PROJECT_NAME } from "@/lib/queries";
import { signalKeysQuery, signalsQuery } from "@/lib/signal-queries";

type Props = {
  params: Promise<{ project: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const t = await getTranslations("loop.goals");
  return { title: t("meta", { project: decodeURIComponent((await params).project) }) };
}

export default async function ProjectGoalsPage({ params, searchParams }: Props) {
  const project = decodeURIComponent((await params).project);
  const t = await getTranslations("states");
  if (!PROJECT_NAME.test(project)) {
    return <NotFoundState title={t("projectNotFoundTitle", { name: project })} description={t("projectNotFoundDescription")} />;
  }
  const api = await serverApi();
  const client = getQueryClient();
  const found = await searchParams;
  if (found.tab === "signals") {
    const query = queryOf(found);
    const keysError = await prefetch(client, signalKeysQuery(() => api, project));
    const seriesError = !keysError && query.key ? await prefetch(client, signalsQuery(() => api, project, seriesFilter(query))) : null;
    return (
      <HydrationBoundary state={dehydrate(client)}>
        <GoalsPage project={project} tab="signals">
          <SignalsPage project={project} query={query} initialError={keysError} seriesError={seriesError} />
        </GoalsPage>
      </HydrationBoundary>
    );
  }
  const [error] = await Promise.all([prefetch(client, goalsQuery(() => api, project)), prefetch(client, loopGoalsQuery(() => api, project))]);
  return (
    <HydrationBoundary state={dehydrate(client)}>
      <GoalsPage project={project} initialError={error} />
    </HydrationBoundary>
  );
}
