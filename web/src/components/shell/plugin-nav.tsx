"use client";

import { useQuery } from "@tanstack/react-query";
import { Puzzle } from "lucide-react";
import dynamic from "next/dynamic";
import type { Route } from "next";

import { browserApi } from "@/lib/api/browser";
import { menuPages, shownPage } from "@/lib/plugin-pages";
import { pluginPageHref, projectPluginsQuery } from "@/lib/plugin-queries";
import { PLUGIN_SETUP, projectSetupQuery, setupReady } from "@/lib/project-setup";

import { isActive, pluginArea, type PluginPlace } from "./nav";

const PluginIcon = dynamic(() => import("./plugin-icons"), { ssr: false, loading: () => <Puzzle aria-hidden="true" /> });

export type PluginNavLink = {
  key: string;
  testId: string;
  name: string;
  icon: React.ReactNode;
  href: Route;
  active: boolean;
  place: PluginPlace;
  pinned: boolean;
};

export function usePluginNavLinks(project: string | null, pathname: string): PluginNavLink[] {
  const { data } = useQuery({
    ...projectPluginsQuery(browserApi, project ?? ""),
    enabled: Boolean(project),
    retry: false,
    staleTime: 60_000,
  });
  const { data: setup } = useQuery({ ...projectSetupQuery(browserApi, project ?? ""), enabled: Boolean(project), retry: false });
  if (!project) return [];
  return menuPages(data ?? []).flatMap(({ plugin, page }) => {
    const href = pluginPageHref(project, plugin.name, page.name);
    const active = isActive(pathname, href, false);
    if (!active && !setupReady(setup, PLUGIN_SETUP[plugin.name])) return [];
    return [{
      key: `${plugin.name}/${page.name}`,
      testId: `nav-plugin-${plugin.name}-${page.name}`,
      name: page.title,
      icon: <PluginIcon name={page.icon} />,
      href,
      active,
      place: pluginArea(page.area),
      pinned: page.pinned ?? false,
    }];
  });
}

export function usePluginPageTitle(project: string | null, plugin: string | undefined, page: string | undefined): string | null {
  const { data } = useQuery({
    ...projectPluginsQuery(browserApi, project ?? ""),
    enabled: Boolean(project && plugin && page),
    retry: false,
    staleTime: 60_000,
  });
  if (!plugin || !page) return null;
  return shownPage(data?.find((item) => item.name === plugin), page)?.title ?? null;
}
