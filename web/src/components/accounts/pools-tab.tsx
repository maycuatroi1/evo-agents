"use client";

import { useQueries, useQuery } from "@tanstack/react-query";
import { ChevronRight, Layers } from "lucide-react";
import { useTranslations } from "next-intl";
import { useMemo, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { browserApi } from "@/lib/api/browser";
import { listedGrants } from "@/lib/listed-grants";
import { whoamiQuery } from "@/lib/queries";

import { AccessCheckBlock } from "./access-check";
import { LazyAccountPoolsGroup } from "./account-pools-lazy";
import { accountPoolsQuery } from "./account-pools-queries";
import { Policies } from "./account-tabs";
import { PoolPage } from "./pool-page";
import { type PoolRow, poolList } from "./pools-model";
import type { Account } from "./queries";

function PoolItem({ row, onOpen }: { row: PoolRow; onOpen: (key: string) => void }) {
  const t = useTranslations("accounts.poolsTab");
  const tPolicy = useTranslations("accounts.policies");
  const { pool, kind } = row;
  const name = kind === "default" ? t("kind.default") : pool.name;
  return (
    <li>
      <button
        type="button"
        onClick={() => onOpen(row.key)}
        className="flex w-full min-w-0 items-center gap-3 px-3 py-2.5 text-left text-sm hover:bg-muted/50 focus-visible:outline-2"
        aria-label={t("open", { pool: name, project: row.project })}
        data-testid="pool-row"
        data-kind={kind}
        data-pool={pool.name}
      >
        <Layers className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        <span className="min-w-0 flex-1 font-mono [overflow-wrap:anywhere]">{name}</span>
        {kind === "default" ? null : <Badge variant="outline">{t(`kind.${kind}`)}</Badge>}
        <span className="hidden text-xs text-muted-foreground sm:inline">{tPolicy(`strategy.${pool.strategy as "round-robin"}`)}</span>
        <span className="text-xs text-muted-foreground tabular-nums" data-testid="pool-row-accounts">
          {t("accounts", { count: pool.accounts.length })}
        </span>
        <span className="hidden text-xs text-muted-foreground md:inline">
          {pool.agents.length > 0 ? pool.agents.map((handle) => `@${handle}`).join(", ") : t("noAgent")}
        </span>
        <ChevronRight className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      </button>
    </li>
  );
}

export function PoolsTab({ accounts }: { accounts: Account[] }) {
  const t = useTranslations("accounts.poolsTab");
  const me = useQuery(whoamiQuery(browserApi));
  const login = me.data?.login ?? null;
  const projects = useMemo(() => listedGrants(me.data).map((grant) => grant.project), [me.data]);
  const results = useQueries({ queries: projects.map((project) => accountPoolsQuery(browserApi, project)) });
  const list = poolList(
    projects.map((project, index) => ({ project, pools: results[index]?.data })),
    login,
  );
  const [open, setOpen] = useState<string | null>(null);
  const opened = open ? list.rows.find((row) => row.key === open) : undefined;
  if (opened) return <PoolPage key={opened.key} row={opened} onBack={() => setOpen(null)} />;
  return (
    <div className="flex flex-col gap-8">
      {projects.length > 0 ? <AccessCheckBlock projects={projects} /> : null}
      <section aria-labelledby="pools-tab-title" className="flex flex-col gap-3" data-testid="pools-tab">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h2 id="pools-tab-title" className="text-[15px] leading-[22px] font-semibold">
            {t("title")}
          </h2>
          <span className="text-sm text-muted-foreground" data-testid="pools-count">
            {t("count", { count: list.count })}
          </span>
          {list.bare.length > 0 ? (
            <span className="text-sm text-muted-foreground" data-testid="pools-bare">
              {t("bare", { count: list.bare.length })}
            </span>
          ) : null}
        </div>
        {projects.length === 0 ? (
          <p className="rounded-md border border-dashed px-3 py-2.5 text-sm text-muted-foreground">{t("noProject")}</p>
        ) : (
          <div className="flex flex-col gap-4">
            {projects.map((project) => {
              const rows = list.rows.filter((row) => row.project === project);
              if (rows.length === 0) return null;
              return (
                <div key={project} className="flex flex-col gap-1.5" data-testid="pools-project" data-project={project}>
                  <h3 className="text-xs font-medium text-muted-foreground">{project}</h3>
                  <ul className="divide-y rounded-lg border bg-card" aria-label={t("of", { project })}>
                    {rows.map((row) => (
                      <PoolItem key={row.key} row={row} onOpen={setOpen} />
                    ))}
                  </ul>
                </div>
              );
            })}
          </div>
        )}
      </section>
      <Policies accounts={accounts} />
      <LazyAccountPoolsGroup />
    </div>
  );
}
