"use client";

import type { Route } from "next";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";
import { type ReactNode, useMemo } from "react";

import { Ago } from "@/components/data/ago";
import { DataCard } from "@/components/data/data-card";
import { CellMain, DataTable, dataTableColumns } from "@/components/data/data-table";
import { Meter } from "@/components/data/meter";
import { toneOf } from "@/components/live/capacity-model";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

import type { CredentialSpend, MemberSpend, PoolQuota } from "./overview-model";
import type { Notification } from "./overview-queries";

export function OverviewSection({ id, title, count, children }: { id: string; title: string; count?: number; children: ReactNode }) {
  return (
    <section aria-labelledby={`overview-${id}-title`} className="flex min-w-0 flex-col gap-3" data-testid={`overview-${id}`}>
      <h2 id={`overview-${id}-title`} className="flex items-center gap-2 text-[15px] leading-[22px] font-semibold">
        {title}
        {count !== undefined ? (
          <span className="text-[13px] font-normal text-fg-subtle tabular-nums" data-testid={`overview-${id}-count`}>
            {count}
          </span>
        ) : null}
      </h2>
      {children}
    </section>
  );
}

export function Calm({ children, testId }: { children: ReactNode; testId: string }) {
  return (
    <p className="flex items-center gap-2 rounded-md border border-dashed px-3 py-2.5 text-sm text-muted-foreground" data-testid={testId}>
      <span className="size-2 shrink-0 rounded-full bg-success-solid" aria-hidden="true" />
      {children}
    </p>
  );
}

function useUsd() {
  const format = useFormatter();
  return (value: number) => format.number(value, { style: "currency", currency: "USD" });
}

export function NeedsYouTable({ items }: { items: Notification[] }) {
  const t = useTranslations("accounts.overview.needsYou");
  const columns = useMemo(() => {
    const helper = dataTableColumns<Notification>();
    return helper.columns([
      helper.accessor("title", {
        header: () => t("item"),
        enableSorting: false,
        meta: { primary: true },
        cell: (info) => (
          <CellMain>
            <span className="size-2 shrink-0 rounded-full bg-attention-solid" aria-hidden="true" />
            <span className="truncate" data-testid="overview-needs-you-title">
              {info.getValue()}
            </span>
          </CellMain>
        ),
      }),
      helper.accessor("created_at", {
        id: "when",
        header: () => t("when"),
        sortFn: "datetime",
        cell: (info) => <Ago value={info.getValue()} never="" />,
      }),
      helper.display({
        id: "action",
        header: () => <span className="sr-only">{t("action")}</span>,
        meta: { actions: true },
        cell: (info) =>
          info.row.original.link ? (
            <Button asChild variant="outline" size="sm" data-testid="overview-needs-you-open">
              <Link href={info.row.original.link as Route} aria-label={t("openLabel", { title: info.row.original.title })}>
                {t("open")}
              </Link>
            </Button>
          ) : null,
      }),
    ]);
  }, [t]);
  return (
    <DataCard>
      <DataTable
        data={items}
        columns={columns}
        caption={t("caption")}
        getRowId={(row) => String(row.id)}
        initialSorting={[{ id: "when", desc: true }]}
        density="compact"
        testId="overview-needs-you-table"
      />
    </DataCard>
  );
}

export function CredentialSpendTable({ rows }: { rows: CredentialSpend[] }) {
  const t = useTranslations("accounts.overview.spend");
  const usd = useUsd();
  const columns = useMemo(() => {
    const helper = dataTableColumns<CredentialSpend>();
    return helper.columns([
      helper.accessor("name", {
        header: () => t("credential"),
        sortFn: "alphanumeric",
        meta: { primary: true },
        cell: (info) => (
          <CellMain>
            <span className="truncate font-mono text-[13px]" data-testid="overview-spend-credential-name">
              {info.getValue()}
            </span>
          </CellMain>
        ),
      }),
      helper.accessor("runs7d", { header: () => t("runs"), sortFn: "basic", meta: { numeric: true } }),
      helper.accessor("cost7d", { header: () => t("cost"), sortFn: "basic", meta: { numeric: true }, cell: (info) => usd(info.getValue()) }),
    ]);
  }, [t, usd]);
  return (
    <DataCard>
      <DataTable
        data={rows}
        columns={columns}
        caption={t("credentialTitle")}
        getRowId={(row) => row.name}
        initialSorting={[{ id: "cost7d", desc: true }]}
        density="compact"
        testId="overview-spend-credential-table"
      />
    </DataCard>
  );
}

export function MemberSpendTable({ rows }: { rows: MemberSpend[] }) {
  const t = useTranslations("accounts.overview.spend");
  const usd = useUsd();
  const columns = useMemo(() => {
    const helper = dataTableColumns<MemberSpend>();
    return helper.columns([
      helper.accessor((row) => row.principal ?? "", {
        id: "member",
        header: () => t("member"),
        sortFn: "alphanumeric",
        meta: { primary: true },
        cell: (info) => (
          <CellMain>
            <span className="truncate" data-testid="overview-spend-member-name">
              {info.row.original.principal ?? t("gone")}
            </span>
          </CellMain>
        ),
      }),
      helper.accessor("runs7d", { header: () => t("runs"), sortFn: "basic", meta: { numeric: true } }),
      helper.accessor("cost7d", { header: () => t("cost"), sortFn: "basic", meta: { numeric: true }, cell: (info) => usd(info.getValue()) }),
    ]);
  }, [t, usd]);
  return (
    <DataCard>
      <DataTable
        data={rows}
        columns={columns}
        caption={t("memberTitle")}
        getRowId={(row) => row.principal ?? ""}
        initialSorting={[{ id: "cost7d", desc: true }]}
        density="compact"
        testId="overview-spend-member-table"
      />
    </DataCard>
  );
}

export function QuotaTable({ rows }: { rows: PoolQuota[] }) {
  const t = useTranslations("accounts.overview.quota");
  const columns = useMemo(() => {
    const helper = dataTableColumns<PoolQuota>();
    return helper.columns([
      helper.accessor("id", {
        id: "pool",
        header: () => t("pool"),
        sortFn: "alphanumeric",
        meta: { primary: true },
        cell: (info) => {
          const row = info.row.original;
          const calm = row.ready > 0;
          return (
            <CellMain sub={t("readyOf", { ready: row.ready, accounts: row.accounts })} danger={!calm}>
              <span className={cn("size-2 shrink-0 rounded-full", calm ? "bg-success-solid" : "bg-danger-solid")} aria-hidden="true" />
              <span className="truncate font-mono text-[13px]" data-testid="overview-quota-pool">
                {info.getValue()}
              </span>
            </CellMain>
          );
        },
      }),
      helper.accessor((row) => row.remaining ?? -1, {
        id: "left",
        header: () => t("left"),
        sortFn: "basic",
        cell: (info) => {
          const left = info.row.original.remaining;
          if (left === null) return <span className="text-fg-subtle">{t("unknown")}</span>;
          const used = 100 - left;
          return (
            <div className="flex min-w-32 items-center gap-2" data-testid="overview-quota-left" data-left={left}>
              <Meter value={left} tone={toneOf(used)} label={t("leftValue", { percent: left })} className="h-1.5 w-24" />
              <span className="tabular-nums">{t("leftValue", { percent: left })}</span>
            </div>
          );
        },
      }),
      helper.accessor((row) => row.resetsAt ?? "", {
        id: "resets",
        header: () => t("resets"),
        sortFn: "text",
        cell: (info) => <Ago value={info.row.original.resetsAt} never={t("unknown")} />,
      }),
    ]);
  }, [t]);
  return (
    <DataCard>
      <DataTable
        data={rows}
        columns={columns}
        caption={t("title")}
        getRowId={(row) => row.id}
        initialSorting={[{ id: "left", desc: false }]}
        density="compact"
        columnClassNames={{ resets: "hidden sm:table-cell" }}
        testId="overview-quota-table"
      />
    </DataCard>
  );
}
