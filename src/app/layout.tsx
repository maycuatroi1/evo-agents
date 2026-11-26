import type { Metadata, Viewport } from "next";
import { Be_Vietnam_Pro, Fraunces, JetBrains_Mono } from "next/font/google";
import type { ReactNode } from "react";
import { PrefsProvider } from "@/components/ui/PrefsProvider";
import { themeCss } from "@/lib/design/tokens";
import { serverPrefs } from "@/lib/i18n/server";
import "./globals.css";

const sans = Be_Vietnam_Pro({
  subsets: ["latin", "latin-ext", "vietnamese"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-be-vietnam",
  display: "swap",
});
const serif = Fraunces({
  subsets: ["latin", "latin-ext", "vietnamese"],
  style: ["normal", "italic"],
  axes: ["opsz"],
  variable: "--font-fraunces",
  display: "swap",
});
const mono = JetBrains_Mono({
  subsets: ["latin", "latin-ext", "vietnamese"],
  weight: ["400", "500"],
  variable: "--font-jetbrains",
  display: "swap",
});

export const metadata: Metadata = { title: "Creative Workspace" };
export const viewport: Viewport = { width: "device-width", initialScale: 1 };

// Theme and language are read on the server from the person's saved choice, so the first paint is already right.
export default async function RootLayout({ children }: { children: ReactNode }) {
  const { theme, locale, login } = await serverPrefs();
  return (
    <html lang={locale} data-theme={theme} className={`${sans.variable} ${serif.variable} ${mono.variable}`}>
      <head>
        <style id="ws-tokens" dangerouslySetInnerHTML={{ __html: themeCss() }} />
      </head>
      <body>
        <PrefsProvider initial={{ theme, locale }} login={login}>
          {children}
        </PrefsProvider>
      </body>
    </html>
  );
}
