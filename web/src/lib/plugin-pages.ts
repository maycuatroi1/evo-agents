import type { PluginPage, ProjectPlugin } from "@/lib/plugin-queries";

export type ShownPage = { plugin: ProjectPlugin; page: PluginPage };

export function pluginOn(plugin: ProjectPlugin): boolean {
  return plugin.enabled && plugin.state === "installed";
}

function showable(page: PluginPage): boolean {
  return page.native || page.url !== null;
}

export function needsConfig(plugin: ProjectPlugin): boolean {
  return plugin.enabled && (plugin.missing_config?.length ?? 0) > 0;
}

export function menuPages(plugins: readonly ProjectPlugin[]): ShownPage[] {
  return plugins
    .filter((plugin) => pluginOn(plugin) && !needsConfig(plugin))
    .flatMap((plugin) => plugin.pages.filter((page) => page.menu && showable(page)).map((page) => ({ plugin, page })));
}

export function shownPage(plugin: ProjectPlugin | undefined, name: string): PluginPage | null {
  if (!plugin || !pluginOn(plugin)) return null;
  const page = plugin.pages.find((item) => item.name === name);
  return page && showable(page) ? page : null;
}

export function pendingPermissions(plugin: ProjectPlugin): string[] {
  return plugin.enabled ? plugin.pending : [];
}
