"use client";

import { Info, Pin, PinOff, Puzzle } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { usePathname, useSearchParams } from "next/navigation";
import { type ReactNode, useMemo, useState } from "react";

import { DataCard } from "@/components/data/data-card";
import { CellMain, DataTable, dataTableColumns } from "@/components/data/data-table";
import { NAME_LINK, Tag } from "@/components/data/identifier";
import { PageHeader } from "@/components/shell/page-header";
import { type HubQueryState, QueryView, useHubQuery } from "@/components/states/query-view";
import { EmptyState, TableSkeleton } from "@/components/states/states";
import { notifyFailure } from "@/components/feedback/toast";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";
import { MENU_PINS, needsConfig, pendingPermissions, pinnable, pinnedPages, pluginOn } from "@/lib/plugin-pages";
import { type PluginPage, pluginPageHref, type ProjectPlugin, projectPluginHref, projectPluginsQuery } from "@/lib/plugin-queries";

import { usePinPages, usePluginFailure, useProjectAdmin } from "./data";
import { ProjectStateBadge, TierTag } from "./parts";
import { ProjectActions } from "./project-actions";

const NARROW_HIDDEN = { tier: "hidden md:table-cell", version: "hidden sm:table-cell", pages: "hidden lg:table-cell" };

function StateCell({ plugin }: { plugin: ProjectPlugin }) {
  const t = useTranslations("plugins.project");
  const pending = pendingPermissions(plugin);
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      <ProjectStateBadge plugin={plugin} />
      {needsConfig(plugin) ? (
        <Tag className="bg-attention-soft text-attention" data-testid="plugin-needs-config">
          {t("needsConfig")}
        </Tag>
      ) : null}
      {pending.length > 0 ? (
        <Tag className="bg-attention-soft text-attention" data-testid="plugin-pending">
          {t("pending", { count: pending.length })}
        </Tag>
      ) : null}
    </span>
  );
}

type PinProps = { project: string; plugin: ProjectPlugin; page: PluginPage; plugins: ProjectPlugin[] };

function PinToggle({ project, plugin, page, plugins }: PinProps) {
  const t = useTranslations("plugins.project");
  const pin = usePinPages(project);
  const failure = usePluginFailure();
  const pinned = pinnedPages(plugins);
  const full = !page.pinned && pinned.length >= MENU_PINS;
  const toggle = async () => {
    const next = page.pinned
      ? pinned.filter((item) => item.plugin !== plugin.name || item.page !== page.name)
      : [...pinned, { plugin: plugin.name, page: page.name }];
    try {
      await pin.mutateAsync(next);
    } catch (error) {
      notifyFailure(t("pinFailed"), failure(error));
    }
  };
  const label = full ? t("pinFull", { limit: MENU_PINS }) : t(page.pinned ? "unpin" : "pin", { page: page.title });
  const Icon = page.pinned ? PinOff : Pin;
  return (
    <Button
      variant="ghost"
      size="icon-sm"
      aria-label={label}
      title={label}
      aria-pressed={page.pinned}
      disabled={full || pin.isPending}
      onClick={() => void toggle()}
      data-testid={`plugin-pin-${plugin.name}-${page.name}`}
    >
      <Icon aria-hidden="true" className={page.pinned ? "text-brand" : undefined} />
    </Button>
  );
}

function PagesCell({ project, plugin, plugins, admin }: { project: string; plugin: ProjectPlugin; plugins: ProjectPlugin[]; admin: boolean }) {
  const t = useTranslations("plugins.project");
  if (plugin.pages.length === 0) return <span className="text-xs text-fg-subtle">{t("noPages")}</span>;
  if (!pluginOn(plugin)) return <span className="text-xs text-fg-subtle">{plugin.pages.map((page) => page.title).join(", ")}</span>;
  return (
    <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
      {plugin.pages.map((page) => (
        <span key={page.name} className="inline-flex items-center gap-0.5">
          <Link href={pluginPageHref(project, plugin.name, page.name)} className="text-[13px] text-brand hover:text-brand-hover">
            {page.title}
          </Link>
          {admin && pinnable(plugin, page) ? <PinToggle project={project} plugin={plugin} page={page} plugins={plugins} /> : null}
        </span>
      ))}
    </span>
  );
}

function PluginsTable({ project, plugins, admin }: { project: string; plugins: ProjectPlugin[]; admin: boolean }) {
  const t = useTranslations("plugins.project");
  const columns = useMemo(() => {
    const helper = dataTableColumns<ProjectPlugin>();
    return helper.columns([
      helper.accessor("title", {
        header: () => t("columns.plugin"),
        sortFn: "alphanumeric",
        meta: { primary: true },
        cell: (info) => {
          const plugin = info.row.original;
          const sub = plugin.description || plugin.publisher;
          return (
            <CellMain sub={sub} subTitle={sub}>
              <Link href={projectPluginHref(project, plugin.name)} className={`${NAME_LINK} truncate`} data-plugin-link={plugin.name}>
                {plugin.title}
              </Link>
            </CellMain>
          );
        },
      }),
      helper.accessor("tier", { header: () => t("columns.tier"), cell: (info) => <TierTag tier={info.getValue()} /> }),
      helper.accessor("version", {
        header: () => t("columns.version"),
        cell: (info) => <span className="font-mono text-xs tabular-nums">{info.getValue()}</span>,
      }),
      helper.display({ id: "pages", header: () => t("columns.pages"), cell: (info) => <PagesCell project={project} plugin={info.row.original} plugins={plugins} admin={admin} /> }),
      helper.display({ id: "state", header: () => t("columns.state"), cell: (info) => <StateCell plugin={info.row.original} /> }),
      ...(admin
        ? [
            helper.display({
              id: "actions",
              header: () => <span className="sr-only">{t("columns.actions")}</span>,
              meta: { actions: true },
              cell: (info) => (
                <div className="flex justify-end gap-1.5">
                  <ProjectActions project={project} plugin={info.row.original} size="sm" />
                </div>
              ),
            }),
          ]
        : []),
    ]);
  }, [t, project, admin, plugins]);

  return (
    <DataTable
      data={plugins}
      columns={columns}
      caption={t("caption", { project })}
      getRowId={(row) => row.name}
      columnClassNames={NARROW_HIDDEN}
      testId="project-plugins-table"
      mobile={(plugin) => ({
        title: plugin.title,
        titleText: plugin.title,
        href: projectPluginHref(project, plugin.name),
        status: <ProjectStateBadge plugin={plugin} />,
        meta: `${plugin.publisher}, ${plugin.version}`,
        data: { "plugin-name": plugin.name },
      })}
    />
  );
}

const TABS = ["installed", "discover"] as const;
type Tab = (typeof TABS)[number];
const tabOf = (value: string | null): Tab => (value === "discover" ? "discover" : "installed");

function useTab(): [Tab, (next: string) => void] {
  const params = useSearchParams();
  const pathname = usePathname();
  const [tab, setTab] = useState<Tab>(() => tabOf(params.get("tab")));
  const set = (next: string) => {
    setTab(tabOf(next));
    const query = tabOf(next) === "discover" ? "?tab=discover" : "";
    window.history.replaceState(null, "", `${pathname}${query}`);
  };
  return [tab, set];
}

function InstalledPanel({ project, admin, state }: { project: string; admin: boolean; state: HubQueryState<ProjectPlugin[]> }) {
  const t = useTranslations("plugins.project");
  return (
    <div className="flex flex-col gap-4">
      {admin ? null : (
        <p className="flex items-start gap-2 rounded-md bg-surface-sunken px-3 py-2.5 text-[13px] text-muted-foreground" role="note" data-testid="plugins-read-only">
          <Info className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          {t("readOnly")}
        </p>
      )}
      <QueryView state={state} loading={<TableSkeleton rows={2} />}>
        {(list) =>
          list.length === 0 ? (
            <EmptyState icon={Puzzle} title={t("emptyTitle")} description={t("emptyDescription")} testId="project-plugins-empty" />
          ) : (
            <section aria-labelledby="project-plugins-title">
              <h2 id="project-plugins-title" className="sr-only">
                {t("caption", { project })}
              </h2>
              <DataCard testId="project-plugins-card">
                <PluginsTable project={project} plugins={list} admin={admin} />
              </DataCard>
            </section>
          )
        }
      </QueryView>
    </div>
  );
}

export function ProjectPluginsPage({
  project,
  initialError,
  discover,
}: {
  project: string;
  initialError: ApiErrorInfo | null;
  discover: ReactNode;
}) {
  const t = useTranslations("plugins.project");
  const state = useHubQuery(projectPluginsQuery(browserApi, project), initialError);
  const admin = useProjectAdmin(project);
  const [tab, setTab] = useTab();
  const plugins = state.status === "success" ? state.data : null;
  const enabled = (plugins ?? []).filter((plugin) => plugin.enabled).length;
  return (
    <div className="flex flex-col gap-6" data-testid="project-plugins">
      <PageHeader
        title={t("title")}
        tags={plugins && plugins.length > 0 ? <Badge variant="secondary">{t("enabledCount", { count: enabled, total: plugins.length })}</Badge> : null}
      />
      <Tabs value={tab} onValueChange={setTab} className="min-w-0">
        <TabsList aria-label={t("tabs.label")}>
          {TABS.map((item) => (
            <TabsTrigger key={item} value={item} data-testid={`plugins-tab-${item}`}>
              {t(`tabs.${item}`)}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent value="installed" data-testid="plugins-panel-installed">
          <InstalledPanel project={project} admin={admin} state={state} />
        </TabsContent>
        <TabsContent value="discover" data-testid="plugins-panel-discover">
          {discover}
        </TabsContent>
      </Tabs>
    </div>
  );
}
