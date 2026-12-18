"use client";

import { useQueries, useQuery } from "@tanstack/react-query";
import { BadgeCheck, CalendarClock, CircleDollarSign, UserRound } from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";
import { useMemo } from "react";

import { DataCard } from "@/components/data/data-card";
import { CellMain, DataTable, dataTableColumns } from "@/components/data/data-table";
import { type Metric, MetricStrip } from "@/components/data/metric-strip";
import { notify, notifyFailure } from "@/components/feedback/toast";
import { capacityQuery } from "@/components/live/capacity-model";
import { TableSkeleton } from "@/components/states/states";
import { Button } from "@/components/ui/button";
import { agentsQuery } from "@/lib/agent-queries";
import { browserApi } from "@/lib/api/browser";
import { listedGrants } from "@/lib/listed-grants";
import { whoamiQuery } from "@/lib/queries";

import { useAgentAccountFailure, useChangeAgentAccount } from "./agent-hooks";
import { allAgentAccountsQuery } from "./agent-queries";
import { accountPoolsQuery } from "./account-pools-queries";
import {
  type Cleanup,
  cleanupRows,
  credentialItems,
  overviewFigures,
  poolQuotas,
  type ProjectPools,
  spendByCredential,
  spendByMember,
} from "./overview-model";
import { credentialItemsQuery, ownSecretsQuery } from "./overview-queries";
import { Calm, CredentialSpendTable, MemberSpendTable, NeedsYouTable, OverviewSection, QuotaTable } from "./overview-tables";
import type { Account } from "./queries";
import { QuotaRefresh } from "./quota-refresh";
import type { CredentialTab } from "./tabs";

type Open = (tab: CredentialTab) => void;

function ResumeAgentAccount({ row }: { row: Extract<Cleanup, { kind: "pausedAgent" }> }) {
  const t = useTranslations("accounts.overview.cleanup");
  const change = useChangeAgentAccount(row.project, row.handle);
  const failureOf = useAgentAccountFailure();
  const resume = async () => {
    try {
      await change.mutateAsync({ name: row.account, body: { paused: false } });
    } catch (error) {
      notifyFailure(t("resumeFailed", { name: row.account }), failureOf(error));
      return;
    }
    notify({ tone: "success", text: t("resumed", { name: row.account }) });
  };
  return (
    <Button variant="outline" size="sm" busy={change.isPending} onClick={() => void resume()} data-testid="overview-cleanup-resume">
      {t("resume")}
    </Button>
  );
}

function CleanupAction({ row, onOpen }: { row: Cleanup; onOpen: Open }) {
  const t = useTranslations("accounts.overview.cleanup");
  if (row.kind === "staleUsage") return <QuotaRefresh account={row.account} />;
  if (row.kind === "pausedAgent") return <ResumeAgentAccount row={row} />;
  const [tab, label] = row.kind === "personal" ? (["secrets", t("review")] as const) : (["pools", t("addPool")] as const);
  return (
    <Button variant="outline" size="sm" onClick={() => onOpen(tab)} data-testid={`overview-cleanup-${row.kind}`}>
      {label}
    </Button>
  );
}

function useCleanupText() {
  const t = useTranslations("accounts.overview.cleanup");
  const format = useFormatter();
  return (row: Cleanup): string => {
    if (row.kind === "personal") return t("personal", { count: row.count });
    if (row.kind === "noPool") return t("noPool", { project: row.project });
    if (row.kind === "pausedAgent") return t("pausedAgent", { name: row.account, handle: row.handle, project: row.project });
    if (row.since === null) return t("usageNever", { name: row.account });
    return t("usageStale", { name: row.account, since: format.dateTime(new Date(row.since), { dateStyle: "medium" }) });
  };
}

function CleanupTable({ rows, onOpen }: { rows: Cleanup[]; onOpen: Open }) {
  const t = useTranslations("accounts.overview.cleanup");
  const text = useCleanupText();
  const columns = useMemo(() => {
    const helper = dataTableColumns<Cleanup>();
    return helper.columns([
      helper.accessor((row) => text(row), {
        id: "item",
        header: () => t("item"),
        enableSorting: false,
        meta: { primary: true },
        cell: (info) => (
          <CellMain>
            <span className="truncate" data-testid="overview-cleanup-text" data-kind={info.row.original.kind}>
              {info.getValue()}
            </span>
          </CellMain>
        ),
      }),
      helper.display({
        id: "action",
        header: () => <span className="sr-only">{t("action")}</span>,
        meta: { actions: true },
        cell: (info) => <CleanupAction row={info.row.original} onOpen={onOpen} />,
      }),
    ]);
  }, [t, text, onOpen]);
  return (
    <DataCard>
      <DataTable data={rows} columns={columns} caption={t("title")} getRowId={(row) => row.key} density="compact" testId="overview-cleanup-table" />
    </DataCard>
  );
}

function useProjectPools(): ProjectPools[] {
  const me = useQuery(whoamiQuery(browserApi));
  const projects = listedGrants(me.data)
    .filter((grant) => grant.role === "admin")
    .map((grant) => grant.project);
  const pools = useQueries({ queries: projects.map((project) => accountPoolsQuery(browserApi, project)) });
  const agents = useQueries({ queries: projects.map((project) => agentsQuery(browserApi, project)) });
  return projects.flatMap((project, index) => {
    const poolList = pools[index]?.data;
    const agentList = agents[index]?.data;
    if (!poolList || !agentList) return [];
    return [{ project, pools: poolList.length, agents: agentList.filter((agent) => agent.deleted_at === null).length }];
  });
}

export function OverviewTab({ accounts, now, onOpen }: { accounts: Account[]; now: number; onOpen: Open }) {
  const t = useTranslations("accounts.overview");
  const format = useFormatter();
  const secrets = useQuery(ownSecretsQuery(browserApi));
  const items = useQuery(credentialItemsQuery(browserApi));
  const capacity = useQuery(capacityQuery(browserApi));
  const agentAccounts = useQuery(allAgentAccountsQuery(browserApi));
  const projects = useProjectPools();

  const secretList = useMemo(() => secrets.data ?? [], [secrets.data]);
  const open = useMemo(() => credentialItems(items.data?.notifications ?? []), [items.data]);
  const figures = useMemo(() => overviewFigures(accounts, secretList, now), [accounts, secretList, now]);
  const byCredential = useMemo(() => spendByCredential(accounts), [accounts]);
  const byMember = useMemo(() => spendByMember(accounts), [accounts]);
  const quotas = useMemo(() => poolQuotas(capacity.data?.pools ?? []), [capacity.data]);
  const cleanup = useMemo(
    () => cleanupRows({ accounts, secrets: secretList, agentAccounts: agentAccounts.data ?? [], projects, now }),
    [accounts, secretList, agentAccounts.data, projects, now],
  );

  const metrics: Metric[] = [
    {
      id: "spend",
      label: t("figures.spend"),
      icon: CircleDollarSign,
      value: figures.spend7d,
      display: format.number(figures.spend7d, { style: "currency", currency: "USD" }),
    },
    {
      id: "claude",
      label: t("figures.claude"),
      icon: BadgeCheck,
      value: figures.claudeTotal,
      display: t("figures.claudeValue", { ready: figures.claudeReady, total: figures.claudeTotal }),
      tone: figures.claudeReady < figures.claudeTotal ? "attention" : undefined,
    },
    { id: "ending", label: t("figures.ending"), icon: CalendarClock, value: figures.ending, tone: "attention" },
    { id: "personal", label: t("figures.personal"), icon: UserRound, value: figures.personal },
  ];

  return (
    <div className="flex flex-col gap-8" data-testid="credentials-overview">
      {open.length > 0 ? (
        <OverviewSection id="needs-you" title={t("needsYou.title")} count={open.length}>
          <NeedsYouTable items={open} />
        </OverviewSection>
      ) : null}
      <MetricStrip label={t("figures.label")} metrics={metrics} testId="overview-figures" />
      <div className="grid min-w-0 grid-cols-1 gap-8 lg:grid-cols-2">
        <OverviewSection id="spend-credential" title={t("spend.credentialTitle")}>
          {byCredential.length > 0 ? <CredentialSpendTable rows={byCredential} /> : <Calm testId="overview-spend-credential-empty">{t("spend.none")}</Calm>}
        </OverviewSection>
        <OverviewSection id="spend-member" title={t("spend.memberTitle")}>
          {byMember.length > 0 ? <MemberSpendTable rows={byMember} /> : <Calm testId="overview-spend-member-empty">{t("spend.none")}</Calm>}
        </OverviewSection>
      </div>
      <OverviewSection id="quota" title={t("quota.title")}>
        {capacity.isPending ? (
          <TableSkeleton rows={2} />
        ) : quotas.length > 0 ? (
          <QuotaTable rows={quotas} />
        ) : (
          <Calm testId="overview-quota-empty">{t("quota.none")}</Calm>
        )}
      </OverviewSection>
      <OverviewSection id="cleanup" title={t("cleanup.title")} count={cleanup.length}>
        {secrets.isPending ? (
          <TableSkeleton rows={2} />
        ) : cleanup.length > 0 ? (
          <CleanupTable rows={cleanup} onOpen={onOpen} />
        ) : (
          <Calm testId="overview-cleanup-empty">{t("cleanup.none")}</Calm>
        )}
      </OverviewSection>
    </div>
  );
}
