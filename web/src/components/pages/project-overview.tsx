"use client";

import { Info, Settings } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { VisibilityTag } from "@/components/data/visibility";
import { PageHeader } from "@/components/shell/page-header";
import { RoleBadge } from "@/components/shell/role-badge";
import { QueryView, useHubQuery } from "@/components/states/query-view";
import { NotFoundState, PageSkeleton } from "@/components/states/states";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/api/browser";
import type { Project } from "@/lib/api/client";
import type { ApiErrorInfo } from "@/lib/api/errors";
import { projectQuery } from "@/lib/queries";

import { projectSettingsHref } from "./links";

function Overview({ project, status }: { project: Project; status: ReactNode }) {
  const t = useTranslations("project");
  return (
    <>
      <PageHeader
        title={project.name}
        tags={
          <>
            <RoleBadge role={project.role} />
            {project.max_level ? <VisibilityTag level={project.max_level} testId="project-visibility" /> : null}
          </>
        }
        actions={
          <Button asChild variant="secondary">
            <Link href={projectSettingsHref(project.name)} data-testid="project-settings-link">
              <Settings aria-hidden="true" />
              {t("settings")}
            </Link>
          </Button>
        }
      />
      {project.role === null ? (
        <Alert>
          <Info aria-hidden="true" />
          <AlertDescription>{t("adminWithoutGrant")}</AlertDescription>
        </Alert>
      ) : (
        status
      )}
    </>
  );
}

export function ProjectOverview({
  name,
  initialError,
  status,
  invalid = false,
}: {
  name: string;
  initialError: ApiErrorInfo | null;
  status: ReactNode;
  invalid?: boolean;
}) {
  const t = useTranslations("states");
  const state = useHubQuery({ ...projectQuery(browserApi, name), enabled: !invalid }, initialError);
  const notFound = (
    <NotFoundState title={t("projectNotFoundTitle", { name })} description={t("projectNotFoundDescription")} />
  );
  if (invalid) return notFound;
  if (state.status === "error" && state.error.status === 404) return notFound;
  return (
    <QueryView state={state} loading={<PageSkeleton />}>
      {(project) => <Overview project={project} status={status} />}
    </QueryView>
  );
}
