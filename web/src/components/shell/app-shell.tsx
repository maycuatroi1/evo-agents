"use client";

import { usePathname } from "next/navigation";
import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { CommandPaletteProvider } from "@/components/palette/palette-context";
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar";
import { useMediaQuery } from "@/hooks/use-media-query";

import { AppSidebar } from "./app-sidebar";
import { parseNavGroups } from "./nav";
import { SectionTabs } from "./section-tabs";
import { ShortcutsProvider } from "./shortcuts";
import { SiteHeader } from "./site-header";
import { useAttentionBadge } from "./use-attention-badge";

const WIDE_QUERY = "(min-width: 64rem)";

type Props = {
  sidebarOpen: boolean;
  navGroups?: string;
  children: ReactNode;
};

export function AppShell({ sidebarOpen, navGroups, children }: Props) {
  const t = useTranslations("app");
  const home = usePathname() === "/";
  const wide = useMediaQuery(WIDE_QUERY);
  useAttentionBadge();
  return (
    <SidebarProvider defaultOpen={sidebarOpen} sheet={home && !wide}>
      <ShortcutsProvider>
        <CommandPaletteProvider>
          <a
            href="#main"
            className="sr-only z-50 rounded-sm bg-primary px-3 py-2 text-sm font-medium text-primary-foreground focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
          >
            {t("skipToContent")}
          </a>
          <AppSidebar openGroups={parseNavGroups(navGroups)} />
          {home ? (
            <main id="main" tabIndex={-1} className="flex min-w-0 flex-1 outline-none">
              {children}
            </main>
          ) : (
            <SidebarInset className="min-w-0">
              <SiteHeader />
              <main id="main" tabIndex={-1} className="flex-1 p-4 outline-none md:p-6">
                <div className="flex w-full flex-col gap-6" data-testid="content-frame">
                  <SectionTabs />
                  {children}
                </div>
              </main>
            </SidebarInset>
          )}
        </CommandPaletteProvider>
      </ShortcutsProvider>
    </SidebarProvider>
  );
}
