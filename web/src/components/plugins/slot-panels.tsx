"use client";

import { useQuery } from "@tanstack/react-query";

import { browserApi } from "@/lib/api/browser";
import { pluginOn } from "@/lib/plugin-pages";
import { type PluginPage, type ProjectPlugin, projectPluginsQuery } from "@/lib/plugin-queries";

import { PluginFrame } from "./plugin-frame";

export type PageSlot = "decide";

export function slotPages(plugins: readonly ProjectPlugin[], slot: PageSlot): { plugin: ProjectPlugin; page: PluginPage }[] {
  return plugins.filter(pluginOn).flatMap((plugin) =>
    plugin.pages.filter((page) => page.slot === slot && !page.native && page.url !== null).map((page) => ({ plugin, page })),
  );
}

export function SlotPanels({ project, slot }: { project: string; slot: PageSlot }) {
  const { data } = useQuery(projectPluginsQuery(browserApi, project));
  if (!data) return null;
  return (
    <>
      {slotPages(data, slot).map(({ plugin, page }) => (
        <PluginFrame key={`${plugin.name}/${page.name}`} project={project} plugin={plugin} page={page} panel />
      ))}
    </>
  );
}
