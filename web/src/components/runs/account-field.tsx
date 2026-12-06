"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useId, useState } from "react";

import { NativeSelect, NativeSelectOptGroup, NativeSelectOption } from "@/components/ui/native-select";
import { browserApi } from "@/lib/api/browser";

import {
  accountsQuery,
  BY_RULES,
  KEEP,
  pickAccount,
  projectAccounts,
  projectSharedAccounts,
  sharedAccountsQuery,
} from "./account-model";
import { AccountUsageNote } from "./account-usage-note";
import { FieldLabel } from "./field-label";
import type { RequestedRuntime } from "./queries";

export function useAccountChoice(project: string, runtime: RequestedRuntime, worker: string | null): [string, (value: string) => void] {
  const accounts = useQuery(accountsQuery(browserApi));
  const [picked, pick] = useState<string | null>(null);
  return [picked ?? pickAccount(accounts.data ?? [], project, runtime, worker), pick];
}

export function AccountField({
  project,
  value,
  onChange,
  disabled = false,
  rerunOf,
}: {
  project: string;
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
  rerunOf?: number;
}) {
  const t = useTranslations("runs.account");
  const ids = useId();
  const accounts = useQuery(accountsQuery(browserApi));
  const shared = useQuery(sharedAccountsQuery(browserApi));
  const bound = projectAccounts(accounts.data ?? [], project);
  const lent = projectSharedAccounts(shared.data ?? [], project);
  const picked = bound.find((account) => account.name === value) ?? lent.find((account) => account.pick === value);
  const info =
    rerunOf !== undefined
      ? t("rerunHint", { id: rerunOf })
      : bound.length === 0 && lent.length === 0 && accounts.isSuccess
        ? t("none", { project })
        : t("hint");
  return (
    <div className="flex min-w-0 flex-col gap-1.5" data-testid="dispatch-account">
      <FieldLabel htmlFor={`${ids}-account`} label={t("label")} info={info} testId="dispatch-account-info" />
      <NativeSelect
        id={`${ids}-account`}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        disabled={disabled}
        className="w-full md:[&_select]:h-9"
        data-testid="dispatch-account-select"
      >
        {rerunOf !== undefined ? <NativeSelectOption value={KEEP}>{t("keep", { id: rerunOf })}</NativeSelectOption> : null}
        <NativeSelectOption value={BY_RULES}>{t("byRules")}</NativeSelectOption>
        {bound.map((account) => (
          <NativeSelectOption key={account.name} value={account.name} disabled={account.state === "paused" || account.state === "expired"}>
            {account.state === "paused" || account.state === "expired" || account.state === "cooling"
              ? t(account.state, { name: account.name, variable: account.env_var })
              : account.workers.length > 0
                ? t("onWorkers", { name: account.name, variable: account.env_var, workers: account.workers.join(", ") })
                : t("option", { name: account.name, variable: account.env_var })}
          </NativeSelectOption>
        ))}
        {lent.length > 0 ? (
          <NativeSelectOptGroup label={t("sharedGroup")} data-testid="dispatch-account-shared">
            {lent.map((account) => {
              const values = { name: account.name, owner: account.owner, variable: account.env_var };
              return (
                <NativeSelectOption
                  key={account.pick}
                  value={account.pick}
                  disabled={account.state === "paused" || account.state === "expired"}
                >
                  {account.state === "paused"
                    ? t("shared_paused", values)
                    : account.state === "expired"
                      ? t("shared_expired", values)
                      : account.state === "cooling"
                        ? t("shared_cooling", values)
                        : t("shared", values)}
                </NativeSelectOption>
              );
            })}
          </NativeSelectOptGroup>
        ) : null}
      </NativeSelect>
      {picked ? <AccountUsageNote account={picked} /> : null}
    </div>
  );
}
