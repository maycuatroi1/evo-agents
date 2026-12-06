import type { MetadataRoute } from "next";
import { getTranslations } from "next-intl/server";

import { serverBranding } from "@/lib/hub-settings-server";

export default async function manifest(): Promise<MetadataRoute.Manifest> {
  const [t, branding] = await Promise.all([getTranslations("app"), serverBranding()]);
  const name = branding?.name ?? t("name");
  return {
    id: "/",
    name,
    short_name: name,
    description: t("description"),
    start_url: "/",
    scope: "/",
    display: "standalone",
    icons: branding?.favicon_url
      ? [{ src: branding.favicon_url }]
      : [
          { src: "/icon.svg", sizes: "any", type: "image/svg+xml" },
          { src: "/icon-192.png", sizes: "192x192", type: "image/png" },
          { src: "/icon-512.png", sizes: "512x512", type: "image/png" },
        ],
  };
}
