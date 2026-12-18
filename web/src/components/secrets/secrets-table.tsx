"use client";

import { RefreshCw, Trash2 } from "lucide-react";
import { useTranslations } from "next-intl";
import { type ReactNode, useMemo } from "react";

import { DataTable, dataTableColumns } from "@/components/data/data-table";
import { When } from "@/components/data/when";
import { Button } from "@/components/ui/button";

import type { Secret } from "./queries";
import { RunsOn, SecretKindBadge, SecretName, SecretStateCell, SharedWith, useTarget } from "./secret-cells";
import { secretState } from "./secret-rows";

const NARROW_HIDDEN = {
  kind: "hidden sm:table-cell",
  runsOn: "hidden md:table-cell",
  sharedWith: "hidden lg:table-cell",
  updated: "hidden xl:table-cell",
};

export type SecretActions = {
  onReplace: (secret: Secret) => void;
  onDelete: (secret: Secret) => void;
  actionsOf?: (name: string) => ReactNode;
};

function RowActions({ secret, onReplace, onDelete, actionsOf, compact = false }: { secret: Secret; compact?: boolean } & SecretActions) {
  const t = useTranslations("secrets");
  return (
    <>
      {actionsOf?.(secret.name)}
      <Button
        type="button"
        variant="ghost"
        size={compact ? "icon" : "sm"}
        aria-label={t("replaceLabel", { name: secret.name })}
        title={compact ? t("replaceLabel", { name: secret.name }) : undefined}
        onClick={() => onReplace(secret)}
        data-testid="secret-replace"
      >
        <RefreshCw aria-hidden="true" />
        {compact ? null : <span className="hidden sm:inline">{t("replace")}</span>}
      </Button>
      <Button
        type="button"
        variant="quiet-danger"
        size={compact ? "icon" : "sm"}
        aria-label={t("deleteLabel", { name: secret.name })}
        title={compact ? t("deleteLabel", { name: secret.name }) : undefined}
        onClick={() => onDelete(secret)}
        data-testid="secret-delete"
      >
        <Trash2 aria-hidden="true" />
        {compact ? null : <span className="hidden sm:inline">{t("delete")}</span>}
      </Button>
    </>
  );
}

export function SecretsTable({
  secrets,
  now,
  caption,
  onReplace,
  onDelete,
  actionsOf,
}: { secrets: Secret[]; now: number | null; caption: string } & SecretActions) {
  const t = useTranslations("secrets");
  const targetOf = useTarget();
  const columns = useMemo(() => {
    const helper = dataTableColumns<Secret>();
    return helper.columns([
      helper.accessor("name", {
        header: () => t("columns.secret"),
        sortFn: "alphanumeric",
        meta: { primary: true },
        cell: (info) => <SecretName secret={info.row.original} target={targetOf(info.row.original)} />,
      }),
      helper.accessor("kind", {
        header: () => t("columns.kind"),
        sortFn: "text",
        cell: (info) => <SecretKindBadge kind={info.getValue()} />,
      }),
      helper.display({
        id: "runsOn",
        header: () => t("columns.runsOn"),
        cell: (info) => <RunsOn secret={info.row.original} />,
      }),
      helper.display({
        id: "sharedWith",
        header: () => t("columns.sharedWith"),
        cell: (info) => <SharedWith secret={info.row.original} />,
      }),
      helper.accessor((row) => (row.expires_at ? new Date(row.expires_at) : new Date(8.64e15)), {
        id: "state",
        header: () => t("columns.state"),
        sortFn: "datetime",
        meta: { numeric: true },
        cell: (info) => <SecretStateCell secret={info.row.original} state={now === null ? null : secretState(info.row.original, now)} />,
      }),
      helper.accessor((row) => new Date(row.updated_at), {
        id: "updated",
        header: () => t("columns.updated"),
        sortFn: "datetime",
        meta: { numeric: true },
        cell: (info) => <When value={info.row.original.updated_at} short />,
      }),
      helper.display({
        id: "actions",
        header: () => <span className="sr-only">{t("columns.actions")}</span>,
        meta: { actions: true },
        cell: (info) => <RowActions secret={info.row.original} onReplace={onReplace} onDelete={onDelete} actionsOf={actionsOf} />,
      }),
    ]);
  }, [t, targetOf, now, onReplace, onDelete, actionsOf]);

  return (
    <DataTable
      data={secrets}
      columns={columns}
      caption={caption}
      getRowId={(row) => row.name}
      initialSorting={[{ id: "name", desc: false }]}
      columnClassNames={NARROW_HIDDEN}
      mobile={(secret) => {
        const target = targetOf(secret);
        return {
          title: secret.name,
          titleText: secret.name,
          titleClassName: "font-mono text-[13px] [overflow-wrap:anywhere]",
          tags: now === null ? null : <SecretStateCell secret={secret} state={secretState(secret, now)} />,
          status: <SecretKindBadge kind={secret.kind} />,
          meta: target.shown,
          metaText: target.text,
          actions: <RowActions secret={secret} onReplace={onReplace} onDelete={onDelete} actionsOf={actionsOf} compact />,
          data: { "secret-name": secret.name },
        };
      }}
    />
  );
}
