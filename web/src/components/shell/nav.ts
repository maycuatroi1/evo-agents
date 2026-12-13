import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  AlarmClock,
  Bandage,
  BookOpen,
  BookMarked,
  Bot,
  Brain,
  Building2,
  ChartColumn,
  Compass,
  FolderKanban,
  GitMerge,
  Globe,
  Goal,
  Hammer,
  Inbox,
  IterationCw,
  LayoutDashboard,
  LayoutGrid,
  ListChecks,
  LockKeyhole,
  type LucideIcon,
  MessageCircle,
  MessagesSquare,
  MoonStar,
  Network,
  Puzzle,
  RadioTower,
  ScrollText,
  Server,
  Settings,
  Shield,
  Sparkles,
  Store,
  Tags,
  Telescope,
  TrendingUp,
  UserRoundCog,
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
  | "workers"
  | "myMemories"
  | "globalSkills"
  | "market"
  | "secrets"
  | "accounts"
  | "admin";

export type NavCount = "openDecisions" | "activeRuns" | "unreadChats";

export type NavGroup = "business" | "development" | "improvement" | "knowledge" | "apps" | "settings";

export const NAV_GROUPS: Record<NavGroup, LucideIcon> = {
  business: Compass,
  development: Hammer,
  improvement: TrendingUp,
  knowledge: BookMarked,
  apps: LayoutGrid,
  settings: Settings,
};

export const NAV_GROUPS_OPEN: readonly NavGroup[] = ["business", "development"];

export const PLUGIN_AREAS: readonly NavGroup[] = ["business", "development", "improvement", "knowledge", "apps"];

export function pluginArea(area: string | null | undefined): NavGroup {
  return PLUGIN_AREAS.find((group) => group === area) ?? "apps";
}

export const NAV_GROUPS_COOKIE = "hub_nav_groups";

export type ProjectNavItem = {
  label: NavLabel;
  icon: LucideIcon;
  segment: string;
  count?: NavCount;
  feature?: FeatureId;
  setup?: SetupFeature;
  group?: NavGroup;
  top?: boolean;
  pluginsBefore?: boolean;
};

export type HubNavItem = {
  label: NavLabel;
  icon: LucideIcon;
  href: Route;
  adminOnly?: boolean;
  count?: NavCount;
  feature?: FeatureId;
  group?: NavGroup;
};

export const HOME_NAV: readonly HubNavItem[] = [
  { label: "home", icon: MessageCircle, href: "/" },
  { label: "today", icon: LayoutDashboard, href: "/today" },
  { label: "inbox", icon: Inbox, href: "/inbox", count: "openDecisions" },
  { label: "chats", icon: MessagesSquare, href: "/chats", count: "unreadChats", feature: "chats" },
];

export const PROJECT_NAV: readonly ProjectNavItem[] = [
  { label: "overview", icon: FolderKanban, segment: "" },
  { label: "systems", icon: Workflow, segment: "systems", top: true },
  { label: "kg", icon: Network, segment: "kg", feature: "kg", top: true },
  { label: "signals", icon: RadioTower, segment: "signals", group: "business" },
  { label: "problems", icon: Bandage, segment: "problems", group: "business" },
  { label: "opportunities", icon: Telescope, segment: "opportunities", group: "business" },
  { label: "goals", icon: Goal, segment: "goals", group: "business" },
  { label: "plans", icon: ListChecks, segment: "plans", group: "development", pluginsBefore: true },
  { label: "runs", icon: Activity, segment: "runs", count: "activeRuns", group: "development" },
  { label: "loop", icon: IterationCw, segment: "loop", group: "development" },
  { label: "mergeQueue", icon: GitMerge, segment: "merge-queue", setup: "merge_queue", group: "development" },
  { label: "releases", icon: Tags, segment: "releases", setup: "releases", group: "development" },
  { label: "cronJobs", icon: AlarmClock, segment: "cron-jobs", setup: "cron_jobs", group: "development" },
  { label: "insights", icon: ChartColumn, segment: "insights", group: "improvement" },
  { label: "curator", icon: MoonStar, segment: "curator", feature: "curator", setup: "curator", group: "improvement" },
  { label: "agents", icon: Bot, segment: "agents", group: "knowledge" },
  { label: "memories", icon: BookOpen, segment: "memories", group: "knowledge" },
  { label: "rules", icon: ScrollText, segment: "rules", group: "knowledge" },
  { label: "skills", icon: Sparkles, segment: "skills", group: "knowledge" },
  { label: "browser", icon: Globe, segment: "browser", setup: "browser", group: "knowledge" },
  { label: "plugins", icon: Puzzle, segment: "plugins", group: "apps", pluginsBefore: true },
];

export const HUB_NAV: readonly HubNavItem[] = [
  { label: "workers", icon: Server, href: "/workers" },
  { label: "org", icon: Building2, href: "/org" },
  { label: "myMemories", icon: Brain, href: "/memories" },
  { label: "globalSkills", icon: Sparkles, href: "/skills" },
  { label: "market", icon: Store, href: "/market", feature: "market" },
  { label: "secrets", icon: LockKeyhole, href: "/secrets", group: "settings" },
  { label: "accounts", icon: UserRoundCog, href: "/accounts", group: "settings" },
  { label: "admin", icon: Shield, href: "/admin", adminOnly: true, group: "settings" },
];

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
