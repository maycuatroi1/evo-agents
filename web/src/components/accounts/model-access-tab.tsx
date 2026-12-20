"use client";

import { useQuery } from "@tanstack/react-query";
import { Plus, UserRoundCog } from "lucide-react";
import { useTranslations } from "next-intl";
import { type ReactNode, useMemo, useState } from "react";

import { DataCard } from "@/components/data/data-card";
import { EmptyState } from "@/components/states/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/api/browser";

import { GatewayNotice, RenewNotice } from "./access-notices";
import type { Actions } from "./account-columns";
import { LazyAgentAccountsGroup } from "./agent-accounts-lazy";
import { preloadLogin } from "./login-lazy";
import { modelAccessTables } from "./model-access-model";
import { ModelAccessTable } from "./model-access-table";
import { ModelsDrawer } from "./models-drawer";
import { gatewayStateQuery, providerAccountsQuery } from "./provider-queries";
import { CLAUDE_TOKEN_VAR, type Account } from "./queries";
import { SharedWithYou } from "./shared-with-you";

const code = (chunks: ReactNode) => <code className="rounded-xs bg-muted px-1 font-mono text-xs text-foreground">{chunks}</code>;

function TableSection({
  id,
  title,
  count,
  action,
  empty,
  children,
}: {
  id: string;
  title: string;
  count: number;
  action: ReactNode;
  empty: string;
  children: ReactNode;
}) {
  return (
    <section aria-labelledby={`access-${id}`} className="flex flex-col gap-3" data-testid={`access-${id}`}>
      <header className="flex items-center gap-2">
        <h2 id={`access-${id}`} className="text-base font-semibold">
          {title}
        </h2>
        <Badge variant="secondary" data-testid={`access-${id}-count`}>
          {count}
        </Badge>
        <span className="ml-auto">{action}</span>
      </header>
      {count > 0 ? (
        <DataCard>{children}</DataCard>
      ) : (
        <p className="rounded-md border border-dashed px-3 py-4 text-sm text-fg-subtle" data-testid={`access-${id}-empty`}>
          {empty}
        </p>
      )}
    </section>
  );
}

export function ModelAccessTab({
  accounts,
  now,
  onCatalog,
  onAddClaude,
  ...actions
}: { accounts: Account[]; now: number; onCatalog: () => void; onAddClaude: () => void } & Actions) {
  const t = useTranslations("accounts");
  const tAccess = useTranslations("accounts.access");
  const tables = useMemo(() => modelAccessTables(accounts), [accounts]);
  const viaGateway = tables.keys.some((account) => account.gateway);
  const providers = useQuery({ ...providerAccountsQuery(browserApi), enabled: viaGateway });
  const gateway = useQuery({ ...gatewayStateQuery(browserApi), enabled: viaGateway });
  const keys = useMemo(() => (providers.data ? new Map(providers.data.map((key) => [key.name, key])) : null), [providers.data]);
  const [drawer, setDrawer] = useState<Account | null>(null);
  const gatewayState = gateway.data === "off" || gateway.data === "error" ? gateway.data : null;
  const none = tables.claude.length === 0 && tables.keys.length === 0;

  return (
    <div className="flex flex-col gap-8" data-testid="model-access">
      <div className="flex flex-col gap-4 empty:hidden">
        <RenewNotice accounts={accounts} now={now} onRenew={actions.onRenew} />
        {viaGateway && gatewayState ? <GatewayNotice state={gatewayState} /> : null}
        {providers.isError && viaGateway ? (
          <p className="text-sm text-danger" role="alert" data-testid="accounts-providers-error">
            {t("provider.loadFailed")}
          </p>
        ) : null}
      </div>
      {none ? (
        <EmptyState icon={UserRoundCog} title={t("empty.title")} description={t.rich("empty.description", { code, variable: CLAUDE_TOKEN_VAR })}>
          <Button onClick={onCatalog} data-testid="accounts-empty-add">
            <Plus aria-hidden="true" />
            {t("addProvider")}
          </Button>
        </EmptyState>
      ) : (
        <>
          <TableSection
            id="claude"
            title={tAccess("claudeTitle")}
            count={tables.claude.length}
            empty={tAccess("claudeNone")}
            action={
              <Button variant="outline" size="sm" onClick={onAddClaude} onPointerEnter={preloadLogin} onFocus={preloadLogin} data-testid="access-claude-add">
                <Plus aria-hidden="true" />
                {tAccess("addClaude")}
              </Button>
            }
          >
            <ModelAccessTable accounts={tables.claude} keys={null} now={now} caption={tAccess("claudeTitle")} testId="access-claude-table" {...actions} />
          </TableSection>
          <TableSection
            id="keys"
            title={tAccess("keysTitle")}
            count={tables.keys.length}
            empty={tAccess("keysNone")}
            action={
              <Button variant="outline" size="sm" onClick={onCatalog} data-testid="access-keys-add">
                <Plus aria-hidden="true" />
                {tAccess("addKey")}
              </Button>
            }
          >
            <ModelAccessTable
              accounts={tables.keys}
              keys={keys}
              now={now}
              caption={tAccess("keysTitle")}
              testId="access-keys-table"
              onModels={setDrawer}
              {...actions}
            />
          </TableSection>
        </>
      )}
      <SharedWithYou now={now} hideEmpty />
      <LazyAgentAccountsGroup now={now} onlyIfAny={none} />
      <ModelsDrawer
        provider={drawer ? (keys?.get(drawer.name) ?? null) : null}
        prefix={drawer?.gateway?.prefix ?? null}
        onOpenChange={(open) => (open ? undefined : setDrawer(null))}
      />
    </div>
  );
}
