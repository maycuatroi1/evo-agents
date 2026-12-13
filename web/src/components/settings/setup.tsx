"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Identifier, NAME_LINK, Tag } from "@/components/data/identifier";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { browserApi } from "@/lib/api/browser";
import { featuresQuery } from "@/lib/hub-settings";
import { projectSetupQuery } from "@/lib/project-setup";

import { MACHINE_COMMANDS, type PendingStep, pendingSteps } from "./setup-model";

function Command({ value }: { value: string }) {
  const t = useTranslations("projectSettings.setup");
  return <Identifier value={value} copy copyLabel={t("copy", { command: value })} className="font-mono" />;
}

function Step({ project, pending }: { project: string; pending: PendingStep }) {
  const t = useTranslations("projectSettings.setup");
  const { step, off } = pending;
  return (
    <li className="flex flex-col gap-1.5 px-3 py-2.5" data-testid="setup-step" data-feature={step.id}>
      <div className="flex flex-wrap items-center gap-2">
        {step.href && !off ? (
          <Link href={step.href(project)} className={NAME_LINK}>
            {t(`features.${step.id}`)}
          </Link>
        ) : (
          <span className="font-medium">{t(`features.${step.id}`)}</span>
        )}
        {off ? <Tag className="bg-muted text-muted-foreground">{t("off")}</Tag> : null}
      </div>
      {off ? (
        <p className="text-sm text-muted-foreground">{t("offBy")}</p>
      ) : step.commands ? (
        <div className="flex flex-col items-start gap-1">
          {step.commands(project).map((command) => (
            <Command key={command} value={command} />
          ))}
        </div>
      ) : null}
    </li>
  );
}

export function ProjectSetupCard({ project }: { project: string }) {
  const t = useTranslations("projectSettings.setup");
  const setup = useQuery(projectSetupQuery(browserApi, project));
  const features = useQuery(featuresQuery(browserApi));
  const pending = pendingSteps(setup.data, features.data, project);
  return (
    <Card data-testid="project-setup">
      <CardHeader>
        <CardTitle>
          <h2>{t("title")}</h2>
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {setup.data ? (
          pending.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("done")}</p>
          ) : (
            <ul className="divide-y rounded-md border">
              {pending.map((entry) => (
                <Step key={entry.step.id} project={project} pending={entry} />
              ))}
            </ul>
          )
        ) : (
          <p className="text-sm text-muted-foreground">{setup.isError ? t("unavailable") : "..."}</p>
        )}
        <div className="flex flex-col gap-1.5">
          <h3 className="text-sm font-medium">{t("machine")}</h3>
          <ul className="flex flex-col gap-1.5">
            {MACHINE_COMMANDS.map((entry) => (
              <li key={entry.id} className="flex flex-col items-start gap-1" data-testid="setup-machine">
                <span className="text-sm text-muted-foreground">{t(`machineCommands.${entry.id}`)}</span>
                <Command value={entry.command(project)} />
              </li>
            ))}
          </ul>
        </div>
      </CardContent>
    </Card>
  );
}
