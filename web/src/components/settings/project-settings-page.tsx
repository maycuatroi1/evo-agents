"use client";

import { Info } from "lucide-react";
import { useTranslations } from "next-intl";

import { PageHeader } from "@/components/shell/page-header";
import { RoleBadge } from "@/components/shell/role-badge";
import { QueryView, useHubQuery } from "@/components/states/query-view";
import { NotFoundState, PageSkeleton } from "@/components/states/states";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { browserApi } from "@/lib/api/browser";
import type { Project } from "@/lib/api/client";
import type { ApiErrorInfo } from "@/lib/api/errors";
import { projectQuery } from "@/lib/queries";

import { AdminTools } from "./admin-tools";
import { Details, Ladder, Repos, Sinks } from "./project-config";
import { OutputSettingsCard } from "./output-settings";
import { ProjectSetupCard } from "./setup";

function Settings({ project }: { project: Project }) {
  const t = useTranslations("projectSettings");
  const tProject = useTranslations("project");
  return (
    <>
      <PageHeader title={t("title", { project: project.name })} tags={<RoleBadge role={project.role} />} testId="project-settings" />
      {project.role === null ? (
        <Alert>
          <Info aria-hidden="true" />
          <AlertDescription>{tProject("adminWithoutGrant")}</AlertDescription>
        </Alert>
      ) : null}
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
        <div className="flex flex-col gap-6">
          <Ladder project={project} />
          <Details project={project} />
          {project.role === null ? null : <OutputSettingsCard project={project} />}
        </div>
        <div className="flex min-w-0 flex-col gap-6">
          <Repos project={project} />
          <Sinks project={project} />
          {project.role === "admin" ? <ProjectSetupCard project={project.name} /> : null}
          {project.role === "admin" ? <AdminTools project={project.name} /> : null}
        </div>
      </div>
    </>
  );
}

export function ProjectSettings({
  name,
  initialError,
  invalid = false,
}: {
  name: string;
  initialError: ApiErrorInfo | null;
  invalid?: boolean;
}) {
  const t = useTranslations("states");
  const state = useHubQuery({ ...projectQuery(browserApi, name), enabled: !invalid }, initialError);
  const notFound = <NotFoundState title={t("projectNotFoundTitle", { name })} description={t("projectNotFoundDescription")} />;
  if (invalid) return notFound;
  if (state.status === "error" && state.error.status === 404) return notFound;
  return (
    <QueryView state={state} loading={<PageSkeleton />}>
      {(project) => <Settings project={project} />}
    </QueryView>
  );
}
