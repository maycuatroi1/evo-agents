import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { MarketRedirect } from "@/components/market/market-page";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("market");
  return { title: t("title") };
}

export default function MarketRoute() {
  return <MarketRedirect />;
}
