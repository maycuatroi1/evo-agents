import { dehydrate } from "@tanstack/react-query";
import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { accountQuery } from "@/components/accounts/queries";
import { HydrationBoundary } from "@/lib/api/hydration-boundary";
import { getQueryClient, prefetch } from "@/lib/api/prefetch";
import { serverApi } from "@/lib/api/server";

import { CredentialView } from "./credential-view";

type Props = { params: Promise<{ name: string }> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const t = await getTranslations("accounts");
  return { title: `${decodeURIComponent((await params).name)} - ${t("credentialsTitle")}` };
}

export default async function CredentialRoute({ params }: Props) {
  const name = decodeURIComponent((await params).name);
  const api = await serverApi();
  const client = getQueryClient();
  await prefetch(client, accountQuery(() => api, name));
  return (
    <HydrationBoundary state={dehydrate(client)}>
      <CredentialView name={name} />
    </HydrationBoundary>
  );
}
