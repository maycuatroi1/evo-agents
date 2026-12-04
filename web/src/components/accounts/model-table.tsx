"use client";

import { useTranslations } from "next-intl";
import { useCallback, useMemo } from "react";

import { DataTable, dataTableColumns } from "@/components/data/data-table";

import { StateCell } from "./account-cells";
import { AccountCell, type Actions, ActionButtons, CostCell, HeldByCell, NARROW_HIDDEN, RunsCell } from "./account-columns";
import { hasUsage, readsQuota } from "./budget-model";
import type { Account } from "./queries";
import { UsageLimits } from "./usage-limits";
import { QuotaRefresh } from "./quota-refresh";

/**
 * The model accounts: the runtime's own sign-in. Each row has its state (a pill only when something is wrong), the
 * projects and workers it serves, its runs, what they cost ("API value" for a Claude subscription), the runs holding
 * it, and its usage limits as bars under the row (a weekly budget's too, and a Z.ai account's with Refresh).
 */
export function ModelTable({
  accounts,
  shared,
  now,
  caption,
  onEdit,
  onPause,
  onRenew,
  onKey,
  onDelete,
  onBudget,
}: { accounts: Account[]; shared: Set<string>; now: number; caption?: string } & Actions) {
  const t = useTranslations("accounts");
  const columns = useMemo(() => {
    const helper = dataTableColumns<Account>();
    return helper.columns([
      helper.accessor("name", {
        header: () => t("columns.account"),
        sortFn: "alphanumeric",
        meta: { primary: true },
        cell: (info) => {
          const account = info.row.original;
          // A provider account's weight and priority always show: its card is where they are changed.
          const ranked = shared.has(account.env_var) || Boolean(account.gateway);
          return <AccountCell account={account} ranked={ranked} shared={account.shares.length > 0} />;
        },
      }),
      helper.accessor("state", { header: () => t("columns.state"), sortFn: "text", cell: (info) => <StateCell account={info.row.original} now={now} /> }),
      helper.display({
        id: "projects",
        header: () => t("columns.projects"),
        cell: (info) => <span className="font-mono text-xs">{info.row.original.projects.join(", ") || "-"}</span>,
      }),
      helper.display({
        id: "workers",
        header: () => t("columns.workers"),
        cell: (info) => {
          const workers = info.row.original.workers;
          return workers.length ? <span className="font-mono text-xs">{workers.join(", ")}</span> : <span className="text-fg-subtle">{t("anyWorker")}</span>;
        },
      }),
      helper.accessor("runs_7d", {
        id: "runs",
        header: () => t("columns.runs"),
        sortFn: "basic",
        meta: { numeric: true },
        cell: (info) => <RunsCell day={info.row.original.runs_24h} week={info.row.original.runs_7d} />,
      }),
      helper.accessor((account) => account.cost_7d_usd ?? 0, {
        id: "cost",
        header: () => t("columns.cost"),
        sortFn: "basic",
        meta: { numeric: true },
        cell: (info) => <CostCell account={info.row.original} />,
      }),
      helper.display({
        id: "heldBy",
        header: () => t("columns.heldBy"),
        cell: (info) => <HeldByCell held={info.row.original.held_by} />,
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
  }, [t, shared, now, onEdit, onPause, onRenew, onKey, onDelete, onBudget]);
  // A Claude or Z.ai account's usage limits, a budget's, or any account's a run reported, under its row at every width;
  // a Z.ai account's with Refresh, which reads its quota from Z.ai again.
  const usage = useCallback(
    (account: Account) =>
      hasUsage(account) ? (
        <UsageLimits account={account} pageNow={now} action={readsQuota(account) ? <QuotaRefresh account={account.name} /> : null} />
      ) : null,
    [now],
  );
  return (
    <DataTable
      data={accounts}
      columns={columns}
      caption={caption ?? t("groups.model.title")}
      getRowId={(row) => row.name}
      initialSorting={[{ id: "name", desc: false }]}
      columnClassNames={NARROW_HIDDEN}
      detail={usage}
      testId="accounts-table"
    />
  );
}
