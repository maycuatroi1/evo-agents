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
};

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
