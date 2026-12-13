"use client";

import { useQuery } from "@tanstack/react-query";
import type { Route } from "next";
import Link from "next/link";
import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { NAME_LINK, Tag } from "@/components/data/identifier";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCaption, TableCell, TableRow } from "@/components/ui/table";
import { browserApi } from "@/lib/api/browser";
import { call } from "@/lib/api/client";
import { FEATURE_IDS, featureOn, featuresQuery } from "@/lib/hub-settings";
import { needsConfig } from "@/lib/plugin-pages";
import { projectPluginHref, projectPluginsHref, projectPluginsQuery } from "@/lib/plugin-queries";

function useBrowserIdentities(project: string) {
  return useQuery({
    queryKey: ["projects", project, "browser-identities"],
    queryFn: ({ signal }) => call(browserApi().GET("/v1/projects/{project}/browser-identities", { params: { path: { project } }, signal })),
  });
}

function useCronJobs(project: string) {
  return useQuery({
    queryKey: ["projects", project, "cron-jobs", "list"],
    queryFn: ({ signal }) => call(browserApi().GET("/v1/projects/{project}/cron-jobs", { params: { path: { project } }, signal })),
  });
}

function Row({ name, href, children, testId }: { name: string; href: Route; children: ReactNode; testId: string }) {
  return (
    <TableRow data-testid={testId}>
      <TableCell className="px-3 py-2 font-medium">
        <Link href={href} className={NAME_LINK}>
          {name}
        </Link>
      </TableCell>
      <TableCell className="px-3 py-2 text-muted-foreground">{children}</TableCell>
    </TableRow>
  );
}

export function AdminTools({ project }: { project: string }) {
  const t = useTranslations("projectSettings.admin");
  const tFeature = useTranslations("projectSettings.admin.featureNames");
  const base = `/p/${encodeURIComponent(project)}`;
  const plugins = useQuery(projectPluginsQuery(browserApi, project));
  const identities = useBrowserIdentities(project);
  const cron = useCronJobs(project);
  const features = useQuery(featuresQuery(browserApi));
  const pending = "...";
  const enabledPlugins = plugins.data?.filter((plugin) => plugin.enabled).length;
  const unconfigured = plugins.data?.filter(needsConfig) ?? [];
  const pausedJobs = cron.data?.filter((job) => job.paused).length;
  const own = features.data?.projects.find((entry) => entry.project === project)?.values ?? {};
  const changed = FEATURE_IDS.filter((id) => id in own);
  return (
    <Card data-testid="project-admin-tools">
      <CardHeader>
        <CardTitle>
          <h2>{t("title")}</h2>
        </CardTitle>
      </CardHeader>
      <CardContent>
        <div className="overflow-hidden rounded-md border">
          <Table scrollLabel={t("title")}>
            <TableCaption className="sr-only">{t("title")}</TableCaption>
            <TableBody>
              <Row name={t("plugins")} href={projectPluginsHref(project)} testId="admin-plugins">
                {plugins.data ? t("pluginsCount", { enabled: enabledPlugins ?? 0, total: plugins.data.length }) : pending}
              </Row>
              {unconfigured.map((plugin) => (
                <Row key={plugin.name} name={plugin.title} href={`${projectPluginHref(project, plugin.name)}#config` as Route} testId="admin-plugin-needs-config">
                  <span className="inline-flex flex-wrap items-center gap-1.5">
                    <Tag className="bg-attention-soft text-attention">{t("needsConfig")}</Tag>
                    <span>{t("missingFields", { fields: (plugin.missing_config ?? []).join(", ") })}</span>
                  </span>
                </Row>
              ))}
              <Row name={t("browser")} href={`${base}/browser` as Route} testId="admin-browser">
                {identities.data ? t("browserCount", { count: identities.data.length }) : pending}
              </Row>
              <Row name={t("cron")} href={`${base}/cron-jobs` as Route} testId="admin-cron">
                {cron.data ? t("cronCount", { count: cron.data.length, paused: pausedJobs ?? 0 }) : pending}
              </Row>
              <TableRow data-testid="admin-features">
                <TableCell className="px-3 py-2 font-medium">{t("features")}</TableCell>
                <TableCell className="px-3 py-2 text-muted-foreground">
                  {features.data
                    ? changed.length === 0
                      ? t("featuresNone")
                      : changed.map((id) => t("featureState", { name: tFeature(id), state: featureOn(features.data, id, project) ? t("on") : t("off") })).join(", ")
                    : pending}
                </TableCell>
              </TableRow>
            </TableBody>
          </Table>
        </div>
      </CardContent>
    </Card>
  );
}
