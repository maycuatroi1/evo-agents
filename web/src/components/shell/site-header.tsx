"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useTranslations } from "next-intl";
import { Fragment } from "react";

import { adminCrumbs } from "@/components/admin/crumbs";
import { InboxBell } from "@/components/inbox/inbox-bell";
import { usePageCrumbLabel } from "@/components/shell/page-crumb";
import { CapacityChip } from "@/components/live/capacity-chip";
import { LiveIndicator } from "@/components/live/live-indicator";
import { PaletteTrigger } from "@/components/palette/palette-trigger";
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from "@/components/ui/breadcrumb";
import { SidebarTrigger } from "@/components/ui/sidebar";
import { useWorkerName } from "@/components/workers/hooks";
import { useChatTitle } from "@/lib/use-chat-title";
import { cn } from "@/lib/utils";

import { HOME_NAV, HUB_NAV, type NavLabel, PROJECT_NAV, projectHref } from "./nav";
import { usePluginPageTitle } from "./plugin-nav";

type Crumb = { label: string; href?: string };

/** The Curator's own pages as the trail names them, by their segment under `/p/{project}/curator`. */
const CURATOR_CRUMBS: Record<string, "curatorProposals" | "curatorHistory" | "curatorGraph" | "curatorRuntime" | "curatorCharter"> = {
  proposals: "curatorProposals",
  history: "curatorHistory",
  graph: "curatorGraph",
  runtime: "curatorRuntime",
  charter: "curatorCharter",
};

/** The merge queue's pages below the queue name themselves (Figures, Policy). */
const MERGE_QUEUE_CRUMBS: Record<string, "mergeQueueFigures" | "mergeQueuePolicy"> = {
  figures: "mergeQueueFigures",
  policy: "mergeQueuePolicy",
};

/** The pages of the visitor's own settings (`/settings/...`), named as the user menu names them. */
const SETTINGS_CRUMBS: Record<string, "autonomy" | "notifications"> = { autonomy: "autonomy", notifications: "notifications" };

/** The last part of a page's path as a crumb: a name as it is, a number as #id. */
function itemLabel(part: string): string {
  let text = part;
  try {
    text = decodeURIComponent(part);
  } catch {
    // a malformed escape: show the part as it is
  }
  return /^[0-9]+$/.test(text) ? `#${text}` : text;
}

function useCrumbs(): Crumb[] {
  const t = useTranslations("nav");
  const tAdmin = useTranslations("admin.nav");
  const tMenu = useTranslations("userMenu");
  const pathname = usePathname();
  const named = usePageCrumbLabel(pathname);
  const parts = pathname.split("/").filter(Boolean);
  const workerName = useWorkerName(parts[0] === "workers" ? parts[1] : undefined);
  const chatTitle = useChatTitle(parts[0] === "chats" ? parts[1] : undefined);
  const pluginPage = parts[0] === "p" && parts[2] === "x";
  const pageTitle = usePluginPageTitle(
    pluginPage ? decodeURIComponent(parts[1]) : null,
    pluginPage ? decodeURIComponent(parts[3] ?? "") : undefined,
    pluginPage ? decodeURIComponent(parts[4] ?? "") : undefined,
  );
  if (parts[0] === "p" && parts[1] && pluginPage) {
    // A plugin's page names itself as its menu item does, after the project.
    const project = decodeURIComponent(parts[1]);
    const crumbs: Crumb[] = [{ label: project, href: projectHref(project) }];
    const page: Crumb = { label: pageTitle ?? itemLabel(parts[4] ?? parts[3] ?? "") };
    const rest = parts.slice(5);
    if (rest.length === 0) return [...crumbs, page];
    // A page below it (a core plugin's native pages: a document, an item of it): the plugin's page links back, the
    // object below it goes by its id and links to itself from deeper pages, and an item at the end goes by its id too.
    const base = `/${parts.slice(0, 5).join("/")}`;
    crumbs.push({ ...page, href: base }, { label: itemLabel(rest[0]), href: rest.length > 1 ? `${base}/${rest[0]}` : undefined });
    if (rest.length > 2) crumbs.push({ label: named ?? itemLabel(rest[rest.length - 1]) });
    return crumbs;
  }
  if (parts[0] === "p" && parts[1]) {
    const project = decodeURIComponent(parts[1]);
    const section = PROJECT_NAV.find((item) => item.segment !== "" && item.segment === parts[2]);
    // The kit's trail starts at the project (Home and the other projects are in the sidebar and the switcher).
    const crumbs: Crumb[] = [{ label: project }];
    if (section) {
      crumbs[0].href = projectHref(project);
      crumbs.push({ label: t(section.label satisfies NavLabel) });
      if (parts[3]) {
        // A page inside the section (a plan, a memory, a skill): the section links back to its list, the item is
        // named by its id (a number as #id), and links to itself when a page below it (a step) is shown.
        crumbs[1].href = projectHref(project, section.segment);
        crumbs.push({
          label: itemLabel(parts[3]),
          href: parts[4] ? projectHref(project, `${section.segment}/${parts[3]}`) : undefined,
        });
        // An agent goes by its handle, as everywhere else: @handle.
        if (section.segment === "agents") crumbs[2].label = `@${itemLabel(parts[3])}`;
        // A run's diff is the one page below an item that names itself in the trail.
        if (section.segment === "runs" && parts[4] === "diff" && !parts[5]) crumbs.push({ label: t("runDiff") });
        // The Curator's pages name themselves (Proposals, History, Charter), and a proposal is #id below Proposals.
        const curatorPage = section.segment === "curator" && Object.hasOwn(CURATOR_CRUMBS, parts[3]) ? CURATOR_CRUMBS[parts[3]] : undefined;
        if (curatorPage) {
          crumbs[2].label = t(curatorPage);
          if (parts[4]) crumbs.push({ label: itemLabel(parts[4]) });
        }
        const mergePage = section.segment === "merge-queue" && Object.hasOwn(MERGE_QUEUE_CRUMBS, parts[3]) ? MERGE_QUEUE_CRUMBS[parts[3]] : undefined;
        if (mergePage) crumbs[2].label = t(mergePage);
        // A work item of the Loop goes by its number under the Loop: /loop/items/12 is #12.
        if (section.segment === "loop" && parts[3] === "items" && parts[4]) crumbs[2] = { label: itemLabel(parts[4]) };
      }
    }
    return crumbs;
  }
  if (parts[0] === "admin") return adminCrumbs(parts.slice(1), t("admin"), tAdmin);
  // The visitor's own settings, which the user menu opens: Settings, then the page.
  const settingsPage = parts[0] === "settings" && Object.hasOwn(SETTINGS_CRUMBS, parts[1] ?? "") ? SETTINGS_CRUMBS[parts[1]] : undefined;
  if (settingsPage) return [{ label: t("groups.settings") }, { label: tMenu(settingsPage) }];
  const hub = [...HOME_NAV, ...HUB_NAV].find((item) => item.href !== "/" && parts[0] === item.href.slice(1));
  // The pools live under Workers: Workers, Pools, then the pool by its name.
  if (hub && parts[0] === "workers" && parts[1] === "pools") {
    const pools = { label: t("pools"), href: parts[2] ? "/workers/pools" : undefined };
    return [{ label: t(hub.label), href: hub.href }, pools, ...(parts[2] ? [{ label: itemLabel(parts[2]) }] : [])];
  }
  // A machine lives under Workers: Workers, then the machine by its hostname once its page has read it.
  if (hub && parts[0] === "workers" && parts[1] === "machines" && parts[2]) {
    return [{ label: t(hub.label), href: hub.href }, { label: named ?? itemLabel(parts[2]) }];
  }
  if (hub && parts.length > 1) {
    // A plugin of the market, /market/{source}/{plugin}, goes by its id rather than its market's number.
    const item = parts[0] === "market" && parts[2] ? parts[2] : parts[1];
    return [{ label: t(hub.label), href: hub.href }, { label: workerName ?? chatTitle ?? itemLabel(item) }];
  }
  if (hub) return [{ label: t(hub.label) }];
  if (parts[0] === "projects" && parts[1] === "new") return [{ label: t("home"), href: "/" }, { label: t("newProject") }];
  return [{ label: t("home") }];
}

/**
 * The kit's top bar: 52 px on the surface, sticky, with the sidebar toggle, the breadcrumb (13 px, slashes between
 * crumbs, the current page in the text colour), then on the right whether the page is current (LiveIndicator, from what
 * the page registered) and the inbox bell, after the field that opens the command palette (Cmd K or Ctrl K).
 */
export function SiteHeader() {
  const t = useTranslations("nav");
  const crumbs = useCrumbs();
  return (
    <header
      data-testid="top-bar"
      className="sticky top-0 z-10 flex h-13 shrink-0 items-center gap-3 border-b bg-card px-4 md:px-6"
    >
      <SidebarTrigger label={t("toggleSidebar")} size="icon" className="-ml-1.5" />
      <Breadcrumb aria-label={t("breadcrumb")} className="min-w-0">
        <BreadcrumbList className="flex-nowrap gap-1.5 text-[13px] text-muted-foreground">
          {crumbs.map((crumb, index) => {
            // Under 768 px the trail keeps its first crumb and the page itself. The page keeps its width (up to three
            // quarters of the trail) and the crumbs before it give way, so a run's "#12" is never cut down to "#.". A
            // crumb alone takes the width it needs: three quarters of a trail that is only itself would cut it short.
            const last = index === crumbs.length - 1;
            const middle = index > 0 && !last;
            const trailing = last && crumbs.length > 1;
            return (
              <Fragment key={`${index}-${crumb.label}`}>
                {index > 0 ? <BreadcrumbSeparator className={cn("text-fg-subtle", middle && "max-md:hidden")}>/</BreadcrumbSeparator> : null}
                <BreadcrumbItem className={cn("min-w-0", middle && "max-md:hidden", trailing && "max-w-[75%] shrink-0")}>
                  {crumb.href ? (
                    <BreadcrumbLink asChild>
                      <Link href={crumb.href as "/"} className="truncate rounded-xs">
                        {crumb.label}
                      </Link>
                    </BreadcrumbLink>
                  ) : (
                    <BreadcrumbPage className="truncate font-medium">{crumb.label}</BreadcrumbPage>
                  )}
                </BreadcrumbItem>
              </Fragment>
            );
          })}
        </BreadcrumbList>
      </Breadcrumb>
      <div className="ml-auto flex min-w-0 shrink-0 items-center gap-1">
        <PaletteTrigger />
        <CapacityChip />
        <LiveIndicator />
        <InboxBell />
      </div>
    </header>
  );
}
