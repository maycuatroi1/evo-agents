import type { Metadata, Viewport } from "next";
import { headers } from "next/headers";
import { NextIntlClientProvider } from "next-intl";
import { getLocale, getTranslations } from "next-intl/server";
import type { ReactNode } from "react";

import { Providers } from "@/components/providers";
import { brandingCss } from "@/lib/hub-settings";
import { serverBranding } from "@/lib/hub-settings-server";
import { mobileHint } from "@/lib/mobile-hint";

import "./fonts/plex.css";
import "./globals.css";

export async function generateMetadata(): Promise<Metadata> {
  const [t, branding] = await Promise.all([getTranslations("app"), serverBranding()]);
  const name = branding?.name ?? t("name");
  return {
    title: { default: name, template: `%s | ${name}` },
    description: t("description"),
    robots: { index: false, follow: false },
    icons: branding?.favicon_url
      ? { icon: branding.favicon_url }
      : { icon: { url: "/icon.svg", type: "image/svg+xml" }, apple: "/apple-icon.png" },
  };
}

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  colorScheme: "light dark",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#ffffff" },
    { media: "(prefers-color-scheme: dark)", color: "#09090b" },
  ],
};

export default async function RootLayout({ children }: { children: ReactNode }) {
  const locale = await getLocale();
  const [requestHeaders, branding] = await Promise.all([headers(), serverBranding()]);
  const nonce = requestHeaders.get("x-nonce") ?? undefined; // set by src/proxy.ts for every page
  const colors = brandingCss(branding?.colors); // the branding's colours over the tokens; none without branding
  return (
    <html lang={locale} suppressHydrationWarning>
      <head>{colors ? <style data-testid="hub-branding">{colors}</style> : null}</head>
      <body className="min-h-svh">
        <NextIntlClientProvider>
          <Providers nonce={nonce} mobile={mobileHint(requestHeaders)}>
            {children}
          </Providers>
        </NextIntlClientProvider>
      </body>
    </html>
  );
}
