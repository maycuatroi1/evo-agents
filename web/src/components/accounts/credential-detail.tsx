"use client";

import { ArrowLeft, Pause, Play, Settings2, Trash2 } from "lucide-react";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";
import { type ReactNode, useState } from "react";

import { notify, notifyFailure } from "@/components/feedback/toast";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

import { AccountDialog } from "./account-dialog";
import { StateCell } from "./account-cells";
import { CostByMember, CredentialRuns } from "./credential-runs";
import { useChangeAccount, useFailure } from "./hooks";
import { resumable } from "./model";
import { type Account } from "./queries";

function Figure({ label, children, testId }: { label: string; children: ReactNode; testId: string }) {
  return (
    <div className="flex min-w-32 flex-col gap-0.5 rounded-lg border bg-card px-3 py-2">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="text-base font-semibold tabular-nums" data-testid={testId}>
        {children}
      </dd>
    </div>
  );
}

function Where({ account }: { account: Account }) {
  const t = useTranslations("accounts.credential.where");
  const list = (items: readonly string[]) => (items.length > 0 ? items.join(", ") : t("none"));
  return (
    <section className="flex flex-col gap-2" aria-label={t("title")} data-testid="credential-where">
      <h2 className="text-sm font-semibold">{t("title")}</h2>
      <p className="text-sm">
        {account.projects.length > 0 ? t("runsGet", { variable: account.env_var, projects: account.projects.join(", ") }) : t("unbound", { variable: account.env_var })}
      </p>
      <dl className="grid gap-1 text-sm sm:grid-cols-[8rem_1fr]">
        <dt className="text-muted-foreground">{t("projects")}</dt>
        <dd>{list(account.projects)}</dd>
        <dt className="text-muted-foreground">{t("workers")}</dt>
        <dd>{account.workers.length > 0 ? account.workers.join(", ") : t("anyWorker")}</dd>
        <dt className="text-muted-foreground">{t("pools")}</dt>
        <dd>{list(account.pools)}</dd>
      </dl>
    </section>
  );
}

function Rotation({ account }: { account: Account }) {
  const t = useTranslations("accounts.credential.rotation");
  const tAccounts = useTranslations("accounts");
  const failureOf = useFailure();
  const { mutateAsync, isPending } = useChangeAccount();
  const [editing, setEditing] = useState(false);
  const paused = resumable(account);
  const toggle = async () => {
    try {
      await mutateAsync({ name: account.name, body: { paused: !paused } });
    } catch (error) {
      notifyFailure(tAccounts(paused ? "resumeFailed" : "pauseFailed", { name: account.name }), failureOf(error));
      return;
    }
    notify({ tone: "success", text: tAccounts(paused ? "resumed" : "paused", { name: account.name }) });
  };
  return (
    <section className="flex flex-col gap-2" aria-label={t("title")} data-testid="credential-rotation">
      <h2 className="text-sm font-semibold">{t("title")}</h2>
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span data-testid="credential-weight">{t("weight", { weight: account.weight })}</span>
        <span data-testid="credential-priority">{t("priority", { priority: account.priority })}</span>
        <Button variant="outline" size="sm" onClick={() => setEditing(true)} data-testid="credential-edit">
          <Settings2 aria-hidden="true" />
          {t("edit")}
        </Button>
        <Button variant="outline" size="sm" busy={isPending} onClick={() => void toggle()} data-testid="credential-pause">
          {paused ? <Play aria-hidden="true" /> : <Pause aria-hidden="true" />}
          {paused ? tAccounts("resume") : tAccounts("pause")}
        </Button>
      </div>
      <AccountDialog account={account} open={editing} onOpenChange={setEditing} />
    </section>
  );
}

export function CredentialDetail({ account, onDelete }: { account: Account; onDelete: () => void }) {
  const t = useTranslations("accounts.credential");
  const format = useFormatter();
  const [now] = useState(() => Date.now());
  const usd = (value: number | null) => (value === null ? "-" : format.number(value, { style: "currency", currency: "USD" }));
  return (
    <div className="flex flex-col gap-6" data-testid="credential-detail" data-credential={account.name}>
      <div className="flex flex-wrap items-center gap-3">
        <Button asChild variant="ghost" size="sm">
          <Link href="/credentials">
            <ArrowLeft aria-hidden="true" />
            {t("back")}
          </Link>
        </Button>
        <h1 className="font-mono text-lg font-semibold [overflow-wrap:anywhere]">{account.name}</h1>
        <Badge variant="outline" className="font-mono">
          {account.env_var}
        </Badge>
        <StateCell account={account} now={now} />
        <Button variant="outline" size="sm" className="ml-auto hover:text-danger" onClick={onDelete} data-testid="credential-delete">
          <Trash2 aria-hidden="true" />
          {t("delete")}
        </Button>
      </div>
      <dl className="flex flex-wrap gap-3" aria-label={t("figures")}>
        <Figure label={t("runs24h")} testId="credential-runs-24h">
          {account.runs_24h}
        </Figure>
        <Figure label={t("runs7d")} testId="credential-runs-7d">
          {account.runs_7d}
        </Figure>
        <Figure label={t("cost24h")} testId="credential-cost-24h">
          {usd(account.cost_24h_usd)}
        </Figure>
        <Figure label={t("cost7d")} testId="credential-cost-7d">
          {usd(account.cost_7d_usd)}
        </Figure>
      </dl>
      <CostByMember account={account} />
      <CredentialRuns name={account.name} />
      <Where account={account} />
      <Rotation account={account} />
    </div>
  );
}
