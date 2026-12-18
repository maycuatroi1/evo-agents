"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { type FormEvent, useId, useState } from "react";

import { notify, notifyFailure } from "@/components/feedback/toast";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Switch } from "@/components/ui/switch";
import { browserApi } from "@/lib/api/browser";

import { type AccountPool, accountPoolKeys, type PoolPolicy, setPoolPolicy } from "./account-pools-queries";
import { signInAgainOn401, useFailure } from "./hooks";
import { type PolicyField, policyBody, type PolicyForm, policyFormOf, policyProblems } from "./pools-model";
import { STRATEGIES, type Strategy } from "./queries";

function NumberField({ label, unit, value, problem, disabled, onChange, testId }: { label: string; unit?: string; value: string; problem: boolean; disabled: boolean; onChange: (value: string) => void; testId: string }) {
  const id = useId();
  return (
    <label htmlFor={id} className="flex flex-col gap-1 text-xs text-muted-foreground">
      {label}
      <span className="flex items-center gap-1.5">
        <Input
          id={id}
          type="text"
          inputMode="numeric"
          value={value}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value)}
          autoComplete="off"
          className="h-8 w-20 tabular-nums"
          aria-invalid={problem || undefined}
          data-testid={testId}
        />
        {unit ? <span aria-hidden="true">{unit}</span> : null}
      </span>
    </label>
  );
}

export function PoolPolicyForm({ pool, readOnly }: { pool: AccountPool; readOnly: boolean }) {
  const t = useTranslations("accounts.poolPage.policy");
  const tPolicy = useTranslations("accounts.policies");
  const failureOf = useFailure();
  const queryClient = useQueryClient();
  const strategyId = useId();
  const [form, setForm] = useState<PolicyForm>(() => policyFormOf(pool));
  const save = useMutation({
    mutationFn: (body: PoolPolicy) => setPoolPolicy(browserApi(), pool.project, pool.name, body),
    onError: (error) => {
      signInAgainOn401(error);
      notifyFailure(t("failed", { pool: pool.name }), failureOf(error));
    },
    onSuccess: () => notify({ tone: "success", text: t("saved", { pool: pool.name }) }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: accountPoolKeys.of(pool.project) }),
  });
  const problems = new Set<PolicyField>(policyProblems(form));
  const body = policyBody(form, pool);
  const set = (patch: Partial<PolicyForm>) => setForm((current) => ({ ...current, ...patch }));
  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (body) save.mutate(body);
  };
  const field = (name: PolicyField, label: string, unit?: string) => (
    <NumberField label={label} unit={unit} value={form[name]} problem={problems.has(name)} disabled={readOnly} onChange={(value) => set({ [name]: value })} testId={`pool-policy-${name}`} />
  );
  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-3 rounded-lg border bg-card p-4" data-testid="pool-policy" noValidate>
      <h3 className="text-sm font-semibold">{t("title")}</h3>
      <div className="flex flex-wrap items-end gap-4">
        <label htmlFor={strategyId} className="flex flex-col gap-1 text-xs text-muted-foreground">
          {t("strategy")}
          <NativeSelect
            id={strategyId}
            size="sm"
            value={form.strategy}
            disabled={readOnly}
            onChange={(event) => set({ strategy: event.target.value as Strategy })}
            data-testid="pool-policy-strategy"
          >
            {STRATEGIES.map((strategy) => (
              <NativeSelectOption key={strategy} value={strategy}>
                {tPolicy(`strategy.${strategy}`)}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </label>
        {field("cooldownMinutes", t("cooldown"), t("minutes"))}
        <label className="flex items-center gap-2 pb-1.5 text-xs text-muted-foreground">
          <Switch checked={form.failover} disabled={readOnly} onCheckedChange={(failover) => set({ failover })} aria-label={t("failover")} data-testid="pool-policy-failover" />
          {t("failover")}
        </label>
        {form.failover ? field("maxFailovers", t("maxFailovers")) : null}
        {form.strategy === "quota-pacing" ? (
          <>
            {field("reservePct", t("reserve"), "%")}
            {field("ceilingPct", t("ceiling"), "%")}
          </>
        ) : null}
      </div>
      {problems.size > 0 ? (
        <p className="text-xs text-danger" role="alert" data-testid="pool-policy-problem">
          {t("problem")}
        </p>
      ) : null}
      {readOnly ? null : (
        <div>
          <Button type="submit" size="sm" busy={save.isPending} disabled={!body} data-testid="pool-policy-save">
            {pool.id === 0 ? t("create") : t("save")}
          </Button>
        </div>
      )}
    </form>
  );
}
