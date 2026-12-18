"use client";

import { ArrowLeft } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

import { AccessCheckBlock } from "./access-check";
import type { AccountPool } from "./account-pools-queries";
import { PoolPolicyForm } from "./pool-policy-form";
import { type PoolRow, type PoolState, poolAccountState, weeklyLeft } from "./pools-model";

const STATE_TONE: Record<PoolState, "success" | "secondary" | "warning" | "destructive"> = {
  ready: "success",
  paused: "secondary",
  cooling: "warning",
  ended: "destructive",
};

function PoolAccounts({ pool, now }: { pool: AccountPool; now: number }) {
  const t = useTranslations("accounts.poolPage.accounts");
  if (pool.accounts.length === 0) {
    return (
      <p className="rounded-md border border-dashed px-3 py-2.5 text-sm text-muted-foreground" data-testid="pool-accounts-empty">
        {t("empty")}
      </p>
    );
  }
  return (
    <div className="rounded-lg border bg-card">
      <Table data-testid="pool-accounts">
        <TableCaption className="sr-only">{t("caption", { pool: pool.name })}</TableCaption>
        <TableHeader>
          <TableRow>
            <TableHead>{t("account")}</TableHead>
            <TableHead className="text-right">{t("weight")}</TableHead>
            <TableHead className="text-right">{t("priority")}</TableHead>
            <TableHead>{t("state")}</TableHead>
            <TableHead className="text-right">{t("weeklyLeft")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {pool.accounts.map((account) => {
            const state = poolAccountState(account, now);
            const left = weeklyLeft(account, now);
            return (
              <TableRow key={account.id} data-testid="pool-account-row" data-account={account.name}>
                <TableCell className="font-mono [overflow-wrap:anywhere]">
                  {account.name}
                  {account.agent ? <span className="ml-1.5 text-xs text-muted-foreground">@{account.agent}</span> : null}
                </TableCell>
                <TableCell className="text-right tabular-nums">{account.weight}</TableCell>
                <TableCell className="text-right tabular-nums">{account.priority}</TableCell>
                <TableCell>
                  <Badge variant={STATE_TONE[state]} data-testid="pool-account-state">
                    {t(`states.${state}`)}
                  </Badge>
                </TableCell>
                <TableCell className="text-right tabular-nums" data-testid="pool-account-weekly">
                  {left === null ? t("unknown") : t("percent", { percent: left })}
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}

export function PoolPage({ row, onBack }: { row: PoolRow; onBack: () => void }) {
  const t = useTranslations("accounts.poolPage");
  const tKind = useTranslations("accounts.poolsTab.kind");
  const [now] = useState(() => Date.now());
  const { pool, project, kind } = row;
  const policyKey = `${pool.strategy}-${pool.cooldown_seconds}-${pool.failover}-${pool.max_failovers}-${pool.hard_reserve_pct}-${pool.five_hour_ceiling_pct}`;
  return (
    <div className="flex flex-col gap-6" data-testid="pool-page" data-pool={pool.name}>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="ghost" size="sm" onClick={onBack} data-testid="pool-page-back">
          <ArrowLeft aria-hidden="true" />
          {t("back")}
        </Button>
        <h2 className="font-mono text-base font-semibold [overflow-wrap:anywhere]">{kind === "default" ? tKind("default") : pool.name}</h2>
        <Badge variant="outline">{project}</Badge>
        <Badge variant="info">{tKind(kind)}</Badge>
      </div>
      <PoolPolicyForm key={policyKey} pool={pool} readOnly={kind === "agent"} />
      <section className="flex flex-col gap-2" aria-label={t("accounts.title")}>
        <h3 className="text-sm font-semibold">{t("accounts.title")}</h3>
        <PoolAccounts pool={pool} now={now} />
      </section>
      <section className="flex flex-col gap-2" aria-label={t("agents.title")}>
        <h3 className="text-sm font-semibold">{t("agents.title")}</h3>
        {pool.agents.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="pool-agents-none">
            {t("agents.none")}
          </p>
        ) : (
          <ul className="flex flex-wrap gap-1.5" data-testid="pool-agents">
            {pool.agents.map((handle) => (
              <li key={handle}>
                <Badge variant="outline" className="font-mono">
                  @{handle}
                </Badge>
              </li>
            ))}
          </ul>
        )}
      </section>
      <AccessCheckBlock projects={[project]} project={project} agent={pool.agent ?? pool.agents[0] ?? ""} />
    </div>
  );
}
