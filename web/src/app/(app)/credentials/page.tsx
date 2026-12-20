import { dehydrate } from "@tanstack/react-query";
import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { accountListQuery } from "@/components/accounts/queries";
import { HydrationBoundary } from "@/lib/api/hydration-boundary";
import { getQueryClient, prefetch } from "@/lib/api/prefetch";
import { serverApi } from "@/lib/api/server";

import { CredentialsView } from "./credentials-view";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("accounts");
  return { title: t("credentialsTitle") };
}

export default async function CredentialsRoute() {
  const api = await serverApi();
  const client = getQueryClient();
  const error = await prefetch(client, accountListQuery(() => api));
  return (
    <HydrationBoundary state={dehydrate(client)}>
      <CredentialsView initialError={error} />
    </HydrationBoundary>
  );
}
