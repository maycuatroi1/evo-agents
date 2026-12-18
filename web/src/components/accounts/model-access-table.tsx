"use client";

import { Boxes } from "lucide-react";
import { useTranslations } from "next-intl";
import { useMemo } from "react";

import { DataTable, dataTableColumns } from "@/components/data/data-table";
import { Button } from "@/components/ui/button";

import { type Actions, ActionButtons } from "./account-columns";
import { CostWeek, NameCell, ProjectsCell, QuotaCell, UseCell } from "./model-access-cells";
import { quotaOf, accountUse } from "./model-access-model";
import type { ProviderAccount } from "./provider-queries";
import type { Account } from "./queries";

const NARROW_HIDDEN = {
  session: "hidden md:table-cell",
  weekly: "hidden md:table-cell",
  models: "hidden sm:table-cell",
  runs24h: "hidden lg:table-cell",
  runs7d: "hidden lg:table-cell",
  cost7d: "hidden sm:table-cell",
  projects: "hidden xl:table-cell",
};

export function ModelAccessTable({
  accounts,
  keys,
  now,
  caption,
  testId,
  onModels,
  ...actions
}: {
  accounts: Account[];
  keys: ReadonlyMap<string, ProviderAccount> | null;
  now: number;
  caption: string;
  testId: string;
  onModels?: (account: Account) => void;
} & Actions) {
  const t = useTranslations("accounts");
  const tAccess = useTranslations("accounts.access");
  const { onEdit, onPause, onRenew, onKey, onDelete, onBudget } = actions;
  const columns = useMemo(() => {
    const helper = dataTableColumns<Account>();
    const subOf = (account: Account) => (account.gateway ? (account.gateway.base_url_host ?? account.gateway.provider) : account.env_var);
    return helper.columns([
      helper.accessor("name", {
        header: () => tAccess("columns.account"),
        sortFn: "alphanumeric",
        meta: { primary: true },
        cell: (info) => <NameCell account={info.row.original} sub={subOf(info.row.original)} />,
      }),
      helper.display({
        id: "use",
        header: () => tAccess("columns.state"),
        cell: (info) => <UseCell account={info.row.original} use={accountUse(info.row.original)} now={now} />,
      }),
      helper.display({
        id: "session",
        header: () => tAccess("columns.session"),
        meta: { numeric: true },
        cell: (info) => <QuotaCell quota={quotaOf(info.row.original, now)} which="session" name={info.row.original.name} />,
      }),
      helper.display({
        id: "weekly",
        header: () => tAccess("columns.weekly"),
        meta: { numeric: true },
        cell: (info) => <QuotaCell quota={quotaOf(info.row.original, now)} which="weekly" name={info.row.original.name} />,
      }),
      ...(onModels
        ? [
            helper.display({
              id: "models",
              header: () => tAccess("columns.models"),
              meta: { numeric: true },
              cell: (info) => {
                const key = keys?.get(info.row.original.name);
                if (!key || key.models.length === 0) return <span className="text-fg-subtle">-</span>;
                return (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="tabular-nums"
                    aria-label={tAccess("modelsLabel", { name: key.name, count: key.models.length })}
                    onClick={() => onModels(info.row.original)}
                    data-testid="access-models-open"
                  >
                    <Boxes aria-hidden="true" />
                    {key.models.length}
                  </Button>
                );
              },
            }),
          ]
        : []),
      helper.accessor("runs_24h", {
        id: "runs24h",
        header: () => tAccess("columns.runs24h"),
        sortFn: "basic",
        meta: { numeric: true },
        cell: (info) => <span data-testid="access-runs-24h">{info.getValue()}</span>,
      }),
      helper.accessor("runs_7d", {
        id: "runs7d",
        header: () => tAccess("columns.runs7d"),
        sortFn: "basic",
        meta: { numeric: true },
        cell: (info) => <span data-testid="access-runs-7d">{info.getValue()}</span>,
      }),
      helper.accessor((row) => row.cost_7d_usd ?? -1, {
        id: "cost7d",
        header: () => tAccess("columns.cost7d"),
        sortFn: "basic",
        meta: { numeric: true },
        cell: (info) => <CostWeek cost={info.row.original.cost_7d_usd} />,
      }),
      helper.display({
        id: "projects",
        header: () => tAccess("columns.projects"),
        cell: (info) => <ProjectsCell projects={info.row.original.projects} />,
      }),
      helper.display({
        id: "actions",
        header: () => <span className="sr-only">{t("columns.actions")}</span>,
        meta: { actions: true },
        cell: (info) => (
          <ActionButtons
            account={info.row.original}
            onEdit={onEdit}
            onPause={onPause}
            onRenew={onRenew}
            onKey={onKey}
            onDelete={onDelete}
            onBudget={onBudget}
          />
        ),
      }),
    ]);
  }, [t, tAccess, now, keys, onModels, onEdit, onPause, onRenew, onKey, onDelete, onBudget]);
  return (
    <DataTable
      data={accounts}
      columns={columns}
      caption={caption}
      getRowId={(row) => row.name}
      initialSorting={[{ id: "name", desc: false }]}
      columnClassNames={NARROW_HIDDEN}
      testId={testId}
    />
  );
}
