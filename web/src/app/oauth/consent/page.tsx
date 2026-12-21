import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { ConsentPage } from "@/components/oauth/consent-page";
import { StatePanel } from "@/components/states/states";
import { serverBranding } from "@/lib/hub-settings-server";
import { Link2Off } from "lucide-react";

type Props = { searchParams: Promise<{ request?: string | string[] }> };

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("consent");
  return { title: t("title"), robots: { index: false, follow: false } };
}

export default async function ConsentRoute({ searchParams }: Props) {
  const { request } = await searchParams;
  const [branding, t, tApp] = await Promise.all([serverBranding(), getTranslations("consent"), getTranslations("app")]);
  if (typeof request !== "string" || request === "") {
    return (
      <main id="main" className="grid min-h-svh place-items-center bg-surface-sunken px-4">
        <StatePanel icon={Link2Off} title={t("invalidTitle")} description={t("invalidBody")} tone="warning" testId="consent-invalid" />
      </main>
    );
  }
  return <ConsentPage request={request} hubName={branding?.name ?? tApp("name")} logoUrl={branding?.logo_url ?? null} />;
}
