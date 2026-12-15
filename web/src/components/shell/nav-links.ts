import type { Route } from "next";
import type { ReactNode } from "react";

import type { NavCount, NavGroup, ProjectNavItem } from "./nav";
import type { ShortcutId } from "./shortcuts";

export type NavLink = {
  key: string;
  testId: string;
  name: string;
  icon: ReactNode;
  href: Route;
  active: boolean;
  shortcut?: ShortcutId;
  count?: NavCount;
  value: number | null;
  group?: NavGroup;
  plugin?: boolean;
  pinned?: boolean;
};

export const MENU_MAX = 15;

export function foldCounts(links: readonly NavLink[]): { count: NavCount; value: number }[] {
  const sums = new Map<NavCount, number>();
  for (const link of links) {
    if (link.count !== undefined && link.value !== null && link.value > 0) {
      sums.set(link.count, (sums.get(link.count) ?? 0) + link.value);
    }
  }
  return [...sums].map(([count, value]) => ({ count, value }));
}

export function withPluginPages(own: readonly ProjectNavItem[], links: readonly NavLink[], pages: readonly NavLink[]): NavLink[] {
  const at = own.findIndex((item) => item.pluginsBefore);
  const cut = at === -1 ? links.length : at;
  return [...links.slice(0, cut), ...pages, ...links.slice(cut)];
}

function pluginPage(link: NavLink): boolean {
  return Boolean(link.plugin) && link.group === "apps";
}

export function fitMenu(links: readonly NavLink[], max = MENU_MAX): NavLink[] {
  const pages = links.filter(pluginPage);
  const room = Math.max(0, max - (links.length - pages.length));
  const offered = pages.some((page) => page.pinned) ? pages.filter((page) => page.pinned) : pages;
  const kept = new Set(offered.slice(0, room));
  const hiddenOpen = pages.some((page) => page.active && !kept.has(page));
  return links
    .filter((link) => !pluginPage(link) || kept.has(link))
    .map((link) => (hiddenOpen && link.key === "plugins" ? { ...link, active: true } : link));
}
