"use client";

import { useQuery } from "@tanstack/react-query";
import { useFormatter, useTranslations } from "next-intl";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { browserApi } from "@/lib/api/browser";

import { Day } from "./account-cells";
import { type Account, accountRunsQuery, RUNS_PAGE } from "./queries";

export function CostByMember({ account }: { account: Account }) {
  const t = useTranslations("accounts.credential.members");
  const format = useFormatter();
  const usd = (value: number) => format.number(value, { style: "currency", currency: "USD" });
  const rows = [...account.cost_by_principal].sort((a, b) => b.cost_month_usd - a.cost_month_usd);
  return (
    <section className="flex flex-col gap-2" aria-label={t("title")} data-testid="credential-members">
      <h2 className="text-sm font-semibold">{t("title")}</h2>
      {rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t("empty")}</p>
      ) : (
        <div className="rounded-lg border bg-card">
          <Table>
            <TableCaption className="sr-only">{t("title")}</TableCaption>
            <TableHeader>
              <TableRow>
                <TableHead>{t("member")}</TableHead>
                <TableHead className="text-right">{t("runs")}</TableHead>
                <TableHead className="text-right">{t("week")}</TableHead>
                <TableHead className="text-right">{t("month")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => (
                <TableRow key={row.principal ?? ""} data-testid="credential-member">
                  <TableCell>{row.principal ?? t("gone")}</TableCell>
                  <TableCell className="text-right tabular-nums">{row.runs_month}</TableCell>
                  <TableCell className="text-right tabular-nums">{usd(row.cost_7d_usd)}</TableCell>
                  <TableCell className="text-right tabular-nums">{usd(row.cost_month_usd)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </section>
  );
}

export function CredentialRuns({ name }: { name: string }) {
  const t = useTranslations("accounts.credential.runs");
  const format = useFormatter();
  const [offset, setOffset] = useState(0);
  const runs = useQuery(accountRunsQuery(browserApi, name, offset));
  const rows = runs.data ?? [];
  return (
    <section className="flex flex-col gap-2" aria-label={t("title")} data-testid="credential-runs">
      <h2 className="text-sm font-semibold">{t("title")}</h2>
      {runs.isError ? (
        <p className="text-sm text-danger" role="alert">
          {t("loadFailed")}
        </p>
      ) : rows.length === 0 && !runs.isPending ? (
        <p className="text-sm text-muted-foreground">{t("empty")}</p>
      ) : (
        <div className="rounded-lg border bg-card">
          <Table>
            <TableCaption className="sr-only">{t("title")}</TableCaption>
            <TableHeader>
              <TableRow>
                <TableHead>{t("run")}</TableHead>
                <TableHead>{t("project")}</TableHead>
                <TableHead>{t("agent")}</TableHead>
                <TableHead>{t("how")}</TableHead>
                <TableHead>{t("at")}</TableHead>
                <TableHead className="text-right">{t("cost")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((run) => (
                <TableRow key={run.run_id} data-testid="credential-run">
                  <TableCell className="tabular-nums">#{run.run_id}</TableCell>
                  <TableCell>{run.project}</TableCell>
                  <TableCell className="font-mono">{run.agent ? `@${run.agent}` : ""}</TableCell>
                  <TableCell>{run.how ? t(`hows.${run.how}`) : ""}</TableCell>
                  <TableCell>
                    <Day value={run.at} />
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{run.cost_usd === null ? "" : format.number(run.cost_usd, { style: "currency", currency: "USD" })}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      <div className="flex gap-2">
        <Button variant="outline" size="sm" disabled={offset === 0} onClick={() => setOffset((current) => Math.max(0, current - RUNS_PAGE))} data-testid="credential-runs-newer">
          {t("newer")}
        </Button>
        <Button variant="outline" size="sm" disabled={rows.length < RUNS_PAGE} onClick={() => setOffset((current) => current + RUNS_PAGE)} data-testid="credential-runs-older">
          {t("older")}
        </Button>
      </div>
    </section>
  );
}
