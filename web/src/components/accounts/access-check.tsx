"use client";

import { useMutation } from "@tanstack/react-query";
import { Route as RouteIcon } from "lucide-react";
import { useTranslations } from "next-intl";
import { type FormEvent, useId, useState } from "react";

import { When } from "@/components/data/when";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { browserApi } from "@/lib/api/browser";

import { type AccessCheck, checkAccess } from "./account-pools-queries";
import { signInAgainOn401, useFailure } from "./hooks";
import { ACCESS_VAR } from "./pools-model";

const RESULT_TONE = { used: "success", skipped: "secondary", not_reached: "outline" } as const;

function AccessResult({ check }: { check: AccessCheck }) {
  const t = useTranslations("accounts.accessCheck");
  return (
    <div className="flex flex-col gap-3" data-testid="access-check-result">
      <p className="text-sm" role="status">
        {check.account ? (
          <span data-testid="access-check-account">{t("gets", { account: check.account, agent: check.agent, variable: check.env_var })}</span>
        ) : (
          <span className="text-danger" data-testid="access-check-none">
            {t("none", { agent: check.agent, variable: check.env_var })}
          </span>
        )}{" "}
        <span className="text-muted-foreground">{check.reason}</span>
        {check.waits_until ? (
          <span className="block text-xs text-muted-foreground">{t.rich("waits", { day: () => <When value={check.waits_until} /> })}</span>
        ) : null}
      </p>
      <ol className="flex flex-col divide-y rounded-md border" aria-label={t("steps")}>
        {check.steps.map((step) => (
          <li key={step.step} className="flex flex-col gap-1 px-3 py-2 text-sm" data-testid="access-check-step" data-step={step.step} data-result={step.result}>
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{t(`step.${step.step}`)}</span>
              <Badge variant={RESULT_TONE[step.result]}>{t(`result.${step.result}`)}</Badge>
            </div>
            <span className="text-xs text-muted-foreground">{step.reason}</span>
            {step.accounts.length > 0 ? (
              <ul className="flex flex-wrap gap-1.5 text-xs">
                {step.accounts.map((account) => (
                  <li key={account.name} className="font-mono">
                    {account.name} <span className="font-sans text-muted-foreground">({t(`state.${account.state}`)})</span>
                  </li>
                ))}
              </ul>
            ) : null}
          </li>
        ))}
      </ol>
    </div>
  );
}

export function AccessCheckBlock({ projects, project: fixed, agent: fixedAgent = "" }: { projects: readonly string[]; project?: string; agent?: string }) {
  const t = useTranslations("accounts.accessCheck");
  const failureOf = useFailure();
  const ids = { project: useId(), variable: useId(), agent: useId() };
  const [project, setProject] = useState(fixed ?? projects[0] ?? "");
  const [variable, setVariable] = useState(ACCESS_VAR);
  const [agent, setAgent] = useState(fixedAgent);
  const check = useMutation({
    mutationFn: () => checkAccess(browserApi(), project, { env_var: variable.trim(), agent: agent.trim().replace(/^@/, "") || null }),
    onError: signInAgainOn401,
  });
  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (project && variable.trim()) check.mutate();
  };
  return (
    <section aria-labelledby={`${ids.project}-title`} className="flex flex-col gap-3 rounded-lg border bg-card p-4" data-testid="access-check">
      <h3 id={`${ids.project}-title`} className="flex items-center gap-2 text-sm font-semibold">
        <RouteIcon className="size-4 text-muted-foreground" aria-hidden="true" />
        {t("title")}
      </h3>
      <form onSubmit={onSubmit} className="flex flex-wrap items-end gap-3" noValidate>
        {fixed ? null : (
          <label htmlFor={ids.project} className="flex flex-col gap-1 text-xs text-muted-foreground">
            {t("project")}
            <NativeSelect id={ids.project} size="sm" value={project} onChange={(event) => setProject(event.target.value)} data-testid="access-check-project">
              {projects.map((name) => (
                <NativeSelectOption key={name} value={name}>
                  {name}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </label>
        )}
        <label htmlFor={ids.variable} className="flex flex-col gap-1 text-xs text-muted-foreground">
          {t("variable")}
          <Input id={ids.variable} className="h-8 w-64 font-mono" value={variable} onChange={(event) => setVariable(event.target.value)} data-testid="access-check-variable" />
        </label>
        <label htmlFor={ids.agent} className="flex flex-col gap-1 text-xs text-muted-foreground">
          {t("agent")}
          <Input id={ids.agent} className="h-8 w-48 font-mono" value={agent} placeholder={t("anyAgent")} onChange={(event) => setAgent(event.target.value)} data-testid="access-check-agent" />
        </label>
        <Button type="submit" size="sm" busy={check.isPending} disabled={!project || !variable.trim()} data-testid="access-check-run">
          {t("run")}
        </Button>
      </form>
      {check.isError ? (
        <p className="text-sm text-danger" role="alert">
          {failureOf(check.error).text}
        </p>
      ) : null}
      {check.data ? <AccessResult check={check.data} /> : null}
    </section>
  );
}
