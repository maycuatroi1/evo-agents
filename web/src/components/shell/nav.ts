import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  AlarmClock,
  Bandage,
  BookOpen,
  Bot,
  Brain,
  Building2,
  ChartColumn,
  FolderKanban,
  GitMerge,
  Globe,
  Goal,
  Hammer,
  Inbox,
  IterationCw,
  KeyRound,
  LayoutDashboard,
  LayoutGrid,
  Library,
  ListChecks,
  type LucideIcon,
  MessageCircle,
  MessagesSquare,
  MoonStar,
  Network,
  Puzzle,
  Rocket,
  ScrollText,
  Server,
  Settings,
  Shield,
  Sparkles,
  Store,
  Tags,
  Telescope,
  Workflow,
} from "lucide-react";
import type { Route } from "next";

import { browserApi } from "@/lib/api/browser";
import { type FeatureId, type Features, featureOn, featuresQuery } from "@/lib/hub-settings";
import { type ProjectSetup, projectSetupQuery, type SetupFeature, setupReady } from "@/lib/project-setup";

export type NavLabel =
  | "home"
  | "today"
  | "inbox"
  | "overview"
  | "work"
  | "knowledge"
  | "plans"
  | "runs"
  | "mergeQueue"
  | "insights"
  | "signals"
  | "problems"
  | "opportunities"
  | "goals"
  | "loop"
  | "curator"
  | "releases"
  | "cronJobs"
  | "browser"
  | "agents"
  | "systems"
  | "chats"
  | "org"
  | "memories"
  | "rules"
  | "skills"
  | "kg"
  | "plugins"
  | "projectSettings"
  | "workers"
  | "credentials"
  | "myMemories"
  | "globalSkills"
  | "market"
  | "admin";

export type NavCount = "openDecisions" | "activeRuns" | "unreadChats";

export type NavGroup = "delivery" | "apps";

export const NAV_GROUPS: Record<NavGroup, LucideIcon> = {
  delivery: Rocket,
  apps: LayoutGrid,
};

export const NAV_GROUPS_OPEN: readonly NavGroup[] = ["delivery", "apps"];

export type NavSection = "goals" | "work" | "knowledge" | "agents";

export const NAV_SECTIONS: Record<NavSection, { icon: LucideIcon; count?: NavCount }> = {
  goals: { icon: Goal },
  work: { icon: Hammer, count: "activeRuns" },
  knowledge: { icon: Library },
  agents: { icon: Bot },
};

export type PluginPlace = NavSection | "apps";

const AREA_PLACES: Record<string, NavSection> = {
  business: "goals",
  development: "work",
  knowledge: "knowledge",
  improvement: "agents",
};

export function pluginArea(area: string | null | undefined): PluginPlace {
  return (area && Object.hasOwn(AREA_PLACES, area) ? AREA_PLACES[area] : undefined) ?? "apps";
}

export const NAV_GROUPS_COOKIE = "hub_nav_groups";

export type ProjectNavItem = {
  label: NavLabel;
  icon: LucideIcon;
  segment: string;
  count?: NavCount;
  feature?: FeatureId;
  setup?: SetupFeature;
  section?: NavSection;
  group?: NavGroup;
  adminOnly?: boolean;
  pluginsBefore?: boolean;
};

export type HubPlace = "home" | "avatar" | "admin" | "none";

export type HubNavItem = {
  label: NavLabel;
  icon: LucideIcon;
  href: Route;
  place?: HubPlace;
  adminOnly?: boolean;
  count?: NavCount;
  feature?: FeatureId;
};

export const HOME_NAV: readonly HubNavItem[] = [
  { label: "home", icon: MessageCircle, href: "/", count: "unreadChats" },
  { label: "inbox", icon: Inbox, href: "/inbox", count: "openDecisions" },
];

export const PROJECT_NAV: readonly ProjectNavItem[] = [
  { label: "overview", icon: FolderKanban, segment: "" },
  { label: "goals", icon: Goal, segment: "goals", section: "goals" },
  { label: "problems", icon: Bandage, segment: "problems", section: "goals" },
  { label: "opportunities", icon: Telescope, segment: "opportunities", section: "goals" },
  { label: "plans", icon: ListChecks, segment: "plans", section: "work", pluginsBefore: true },
  { label: "loop", icon: IterationCw, segment: "loop", section: "work" },
  { label: "runs", icon: Activity, segment: "runs", count: "activeRuns", section: "work" },
  { label: "insights", icon: ChartColumn, segment: "insights", section: "work" },
  { label: "cronJobs", icon: AlarmClock, segment: "cron-jobs", setup: "cron_jobs", section: "work" },
  { label: "mergeQueue", icon: GitMerge, segment: "merge-queue", setup: "merge_queue", group: "delivery" },
  { label: "releases", icon: Tags, segment: "releases", setup: "releases", group: "delivery" },
  { label: "kg", icon: Network, segment: "kg", feature: "kg", section: "knowledge" },
  { label: "memories", icon: BookOpen, segment: "memories", section: "knowledge", pluginsBefore: true },
  { label: "rules", icon: ScrollText, segment: "rules", section: "knowledge" },
  { label: "skills", icon: Sparkles, segment: "skills", section: "knowledge" },
  { label: "systems", icon: Workflow, segment: "systems", section: "agents" },
  { label: "agents", icon: Bot, segment: "agents", section: "agents" },
  { label: "curator", icon: MoonStar, segment: "curator", feature: "curator", setup: "curator", section: "agents" },
  { label: "browser", icon: Globe, segment: "browser", setup: "browser", section: "agents" },
  { label: "plugins", icon: Puzzle, segment: "plugins", group: "apps", pluginsBefore: true },
  { label: "projectSettings", icon: Settings, segment: "settings", adminOnly: true },
];

export const HUB_NAV: readonly HubNavItem[] = [
  { label: "today", icon: LayoutDashboard, href: "/today", place: "home" },
  { label: "chats", icon: MessagesSquare, href: "/chats", place: "home", count: "unreadChats", feature: "chats" },
  { label: "workers", icon: Server, href: "/workers", place: "avatar" },
  { label: "credentials", icon: KeyRound, href: "/credentials", place: "avatar" },
  { label: "org", icon: Building2, href: "/org", place: "avatar" },
  { label: "myMemories", icon: Brain, href: "/memories", place: "avatar" },
  { label: "globalSkills", icon: Sparkles, href: "/skills", place: "avatar" },
  { label: "market", icon: Store, href: "/market", place: "none", feature: "market" },
  { label: "admin", icon: Shield, href: "/admin", place: "admin", adminOnly: true },
];

export function sectionItems(section: NavSection): ProjectNavItem[] {
  return PROJECT_NAV.filter((item) => item.section === section);
}

export function homeActive(pathname: string): boolean {
  return pathname === "/" || HUB_NAV.some((item) => item.place === "home" && isActive(pathname, item.href, false));
}

export type NavRow<T> = { kind: "item"; item: T } | { kind: "group"; group: NavGroup; items: T[] };

export function navRows<T extends { group?: NavGroup }>(items: readonly T[]): NavRow<T>[] {
  const rows: NavRow<T>[] = [];
  const held = new Map<NavGroup, T[]>();
  for (const item of items) {
    if (!item.group) {
      rows.push({ kind: "item", item });
      continue;
    }
    const group = held.get(item.group);
    if (group) {
      group.push(item);
      continue;
    }
    const fresh = [item];
    held.set(item.group, fresh);
    rows.push({ kind: "group", group: item.group, items: fresh });
  }
  return rows.map((row) => (row.kind === "group" && row.items.length === 1 ? { kind: "item", item: row.items[0] } : row));
}

const FOLDS = Object.keys(NAV_GROUPS) as NavGroup[];

export function parseNavGroups(value: string | undefined): NavGroup[] {
  const open = new Set<string>(NAV_GROUPS_OPEN);
  let names: string[] = [];
  try {
    names = value ? decodeURIComponent(value).split(",") : [];
  } catch {
    names = [];
  }
  for (const name of names) {
    if (name.startsWith("-")) open.delete(name.slice(1));
    else open.add(name);
  }
  return FOLDS.filter((group) => open.has(group));
}

export function writeNavGroups(open: Iterable<NavGroup>): void {
  const shown = new Set(open);
  const names = FOLDS.flatMap((group) => {
    const first = NAV_GROUPS_OPEN.includes(group);
    if (shown.has(group) !== first) return [first ? `-${group}` : group];
    return [];
  });
  const value = encodeURIComponent(names.sort().join(","));
  document.cookie = `${NAV_GROUPS_COOKIE}=${value}; path=/; max-age=31536000; samesite=lax`;
}

export function projectHref(project: string, segment = ""): Route {
  const base = `/p/${encodeURIComponent(project)}`;
  return (segment ? `${base}/${segment}` : base) as Route;
}

export function isActive(pathname: string, href: string, exact: boolean): boolean {
  if (exact || href === "/") return pathname === href;
  return pathname === href || pathname.startsWith(`${href}/`);
}

type Gated = { feature?: FeatureId; setup?: SetupFeature };

export function navShown(features: Features | undefined, setup: ProjectSetup | undefined, item: Gated, project?: string | null, active = false): boolean {
  if (!featureOn(features, item.feature, project)) return false;
  return active || !project || setup?.project !== project || setupReady(setup, item.setup);
}

export function useNavShown(setupOf?: string | null): (item: Gated, project?: string | null, active?: boolean) => boolean {
  const { data: features } = useQuery(featuresQuery(browserApi));
  const { data: setup } = useQuery({ ...projectSetupQuery(browserApi, setupOf ?? ""), enabled: Boolean(setupOf), retry: false });
  return (item, project, active) => navShown(features, setup, item, project, active);
}

export function countText(count: number): string {
  return count > 99 ? "99+" : String(count);
}
