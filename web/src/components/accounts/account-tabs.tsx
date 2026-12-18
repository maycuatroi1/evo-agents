"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { TableSkeleton } from "@/components/states/states";
import { browserApi } from "@/lib/api/browser";

import { LazyAccountPoolsGroup } from "./account-pools-lazy";
import { policyRows } from "./model";
import { PolicySection } from "./policy-section";
import { type Account, policiesQuery } from "./queries";

export function Policies({ accounts }: { accounts: Account[] }) {
  const t = useTranslations("accounts.policies");
  const policies = useQuery(policiesQuery(browserApi));
  if (policies.isPending) return <TableSkeleton rows={2} />;
  if (policies.isError) {
    return (
      <p className="text-sm text-danger" role="alert" data-testid="account-policies-error">
        {t("loadFailed")}
      </p>
    );
  }
  return <PolicySection rows={policyRows(accounts, policies.data)} />;
}

export function PoolsTab({ accounts }: { accounts: Account[] }) {
  return (
    <div className="flex flex-col gap-8">
      <Policies accounts={accounts} />
      <LazyAccountPoolsGroup />
    </div>
  );
}
