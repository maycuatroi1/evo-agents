"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { browserApi } from "@/lib/api/browser";
import { projectsQuery, whoamiQuery } from "@/lib/queries";

import {
  isActive,
  NAV_SECTIONS,
  type NavGroup,
  type NavLabel,
  type NavSection,
  type PluginPlace,
  PROJECT_NAV,
  type ProjectNavItem,
  projectHref,
  useNavShown,
} from "./nav";
import { useNavCounts } from "./nav-counts";
import { type NavLink, withPluginPages } from "./nav-links";
import { usePluginNavLinks } from "./plugin-nav";
import { NAV_SHORTCUTS } from "./shortcuts";

export type ProjectMenu = {
  tabs: Record<NavSection, NavLink[]>;
  section: (section: NavSection) => NavLink | null;
  page: (label: NavLabel) => NavLink | null;
  fold: (group: NavGroup) => NavLink[];
};

const SECTIONS = Object.keys(NAV_SECTIONS) as NavSection[];

export function useProjectMenu(project: string | null, pathname: string): ProjectMenu | null {
  const t = useTranslations("nav");
  const counts = useNavCounts(project);
  const shown = useNavShown(project);
  const plugins = usePluginNavLinks(project, pathname);
  const { data: me } = useQuery(whoamiQuery(browserApi));
  const { data: projects } = useQuery(projectsQuery(browserApi));
  if (!project) return null;
  const projectAdmin = Boolean(me?.admin) || projects?.find((item) => item.name === project)?.role === "admin";

  const link = (item: ProjectNavItem): NavLink => {
    const href = projectHref(project, item.segment);
    return {
      key: item.label,
      testId: `nav-${item.label}`,
      name: t(item.label),
      icon: <item.icon aria-hidden="true" />,
      href,
      active: isActive(pathname, href, item.segment === ""),
      shortcut: NAV_SHORTCUTS[item.label],
      count: item.count,
      value: item.count ? counts[item.count] : null,
      group: item.group,
    };
  };
  const visible = PROJECT_NAV.filter(
    (item) => (!item.adminOnly || projectAdmin) && shown(item, project, isActive(pathname, projectHref(project, item.segment), item.segment === "")),
  );
  const pluginLinks = (place: PluginPlace): NavLink[] =>
    plugins
      .filter((page) => page.place === place)
      .map(({ key, testId, name, icon, href, active, pinned }) => ({
        key,
        testId,
        name,
        icon,
        href,
        active,
        value: null,
        plugin: true,
        pinned,
        group: place === "apps" ? "apps" : undefined,
      }));
  const placed = (own: ProjectNavItem[], place: PluginPlace) => withPluginPages(own, own.map(link), pluginLinks(place));
  const tabs = Object.fromEntries(
    SECTIONS.map((section) => [section, placed(visible.filter((item) => item.section === section), section)]),
  ) as Record<NavSection, NavLink[]>;

  const section = (id: NavSection): NavLink | null => {
    const list = tabs[id];
    if (!list.length) return null;
    const { icon: Icon, count } = NAV_SECTIONS[id];
    return {
      key: `section-${id}`,
      testId: `nav-${id}`,
      name: t(id),
      icon: <Icon aria-hidden="true" />,
      href: (list.find((tab) => !tab.plugin) ?? list[0]).href,
      active: list.some((tab) => tab.active),
      count,
      value: count ? counts[count] : null,
    };
  };
  const page = (label: NavLabel): NavLink | null => {
    const item = visible.find((entry) => entry.label === label && !entry.section && !entry.group);
    return item ? link(item) : null;
  };
  const fold = (group: NavGroup): NavLink[] => {
    const own = visible.filter((item) => item.group === group);
    return group === "apps" ? placed(own, "apps") : own.map(link);
  };
  return { tabs, section, page, fold };
}
