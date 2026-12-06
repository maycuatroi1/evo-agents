import { dehydrate } from "@tanstack/react-query";
import { cookies } from "next/headers";
import type { ReactNode } from "react";

import { AppShell } from "@/components/shell/app-shell";
import { ShellError } from "@/components/shell/shell-error";
import { HydrationBoundary } from "@/lib/api/hydration-boundary";
import { getQueryClient, prefetch } from "@/lib/api/prefetch";
import { serverApi } from "@/lib/api/server";
import { brandingQuery, featuresQuery } from "@/lib/hub-settings";
import { projectsQuery, whoamiQuery } from "@/lib/queries";

import { MessageCards } from "./message-cards";

export default async function AppLayout({ children }: { children: ReactNode }) {
  const [api, cookieStore] = await Promise.all([serverApi(), cookies()]);
  const client = getQueryClient();
  const [meError] = await Promise.all([
    prefetch(client, whoamiQuery(() => api)),
    prefetch(client, projectsQuery(() => api)),
    prefetch(client, brandingQuery(() => api)),
    prefetch(client, featuresQuery(() => api)),
  ]);
  if (meError) return <ShellError error={meError} />;
  const sidebarOpen = cookieStore.get("sidebar_state")?.value !== "false";
  // The sidebar's open folds (shell/nav.ts, NAV_GROUPS_COOKIE), so it renders as the visitor left it.
  const navGroups = cookieStore.get("hub_nav_groups")?.value;
  return (
    <HydrationBoundary state={dehydrate(client)}>
      <AppShell sidebarOpen={sidebarOpen} navGroups={navGroups}>
        <MessageCards>{children}</MessageCards>
      </AppShell>
    </HydrationBoundary>
  );
}
