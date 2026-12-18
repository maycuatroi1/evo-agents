"use client";

import { useTranslations } from "next-intl";
import { useMemo } from "react";

import type { DataListRow } from "@/components/data/data-list";
import { DataTable, dataTableColumns } from "@/components/data/data-table";
import { Badge } from "@/components/ui/badge";

import { type AdminCredential, type CREDENTIAL_STATES } from "./data";
import { When } from "./when";

const NARROW_HIDDEN = {
  target: "hidden md:table-cell",
  projects: "hidden lg:table-cell",
  binding: "hidden xl:table-cell",
  ends: "hidden lg:table-cell",
  lastLeased: "hidden xl:table-cell",
  written: "hidden 2xl:table-cell",
  shares: "hidden sm:table-cell",
};

const STATE_VARIANT = {
  ready: "success",
  "ends-soon": "warning",
  expired: "warning",
  paused: "outline",
  cooling: "outline",
  "needs-relogin": "warning",
} as const satisfies Record<(typeof CREDENTIAL_STATES)[number], "success" | "warning" | "outline">;

export function CredentialStateBadge({ state }: { state: AdminCredential["state"] }) {
  const t = useTranslations("admin.credentials.states");
  return (
    <Badge variant={STATE_VARIANT[state]} data-state={state}>
      {t(state)}
    </Badge>
  );
}

type Translate = ReturnType<typeof useTranslations<"admin.credentials">>;

const ownerOf = (t: Translate, row: AdminCredential) => row.owner ?? t("agentOwner", { handle: row.agent ?? "" });
const projectsOf = (t: Translate, row: AdminCredential) => (row.projects.length ? row.projects.join(", ") : t("personal"));
const bindingOf = (t: Translate, row: AdminCredential) => {
  const bound = [...row.workers, ...row.pools];
  return bound.length ? bound.join(", ") : t("anyWorker");
};

export function CredentialsTable({ credentials, caption }: { credentials: AdminCredential[]; caption: string }) {
  const t = useTranslations("admin.credentials");
  const columns = useMemo(() => {
    const helper = dataTableColumns<AdminCredential>();
    const text = (id: "owner" | "projects" | "binding", read: (row: AdminCredential) => string) =>
      helper.display({
        id,
        header: () => t(`columns.${id}`),
        cell: (info) => <span className="block max-w-56 truncate" title={read(info.row.original)}>{read(info.row.original)}</span>,
      });
    return helper.columns([
      text("owner", (row) => ownerOf(t, row)),
      helper.accessor("name", {
        header: () => t("columns.name"),
        enableSorting: false,
        cell: (info) => <span className="font-medium text-foreground [overflow-wrap:anywhere]">{info.getValue()}</span>,
      }),
      helper.accessor("kind", {
        header: () => t("columns.kind"),
        enableSorting: false,
        cell: (info) => t(`kinds.${info.getValue()}`),
      }),
      helper.display({
        id: "target",
        header: () => t("columns.target"),
        cell: (info) => <span className="font-mono text-xs [overflow-wrap:anywhere]">{info.row.original.env_var ?? info.row.original.url_prefix}</span>,
      }),
      text("projects", (row) => projectsOf(t, row)),
      text("binding", (row) => bindingOf(t, row)),
      helper.accessor("state", {
        header: () => t("columns.state"),
        enableSorting: false,
        cell: (info) => <CredentialStateBadge state={info.getValue()} />,
      }),
      helper.accessor("expires_at", {
        id: "ends",
        header: () => t("columns.ends"),
        enableSorting: false,
        meta: { numeric: true },
        cell: (info) => <When value={info.getValue()} never={t("noEnd")} short />,
      }),
      helper.accessor("last_leased_at", {
        id: "lastLeased",
        header: () => t("columns.lastLeased"),
        enableSorting: false,
        meta: { numeric: true },
        cell: (info) => <When value={info.getValue()} never={t("never")} short />,
      }),
      helper.accessor("updated_at", {
        id: "written",
        header: () => t("columns.written"),
        enableSorting: false,
        meta: { numeric: true },
        cell: (info) => <When value={info.getValue()} short />,
      }),
      helper.accessor("shares", {
        header: () => t("columns.shares"),
        enableSorting: false,
        meta: { numeric: true },
        cell: (info) => <span className="tabular-nums">{info.getValue()}</span>,
      }),
    ]);
  }, [t]);

  const mobile = (row: AdminCredential): DataListRow => ({
    title: row.name,
    titleText: row.name,
    status: <CredentialStateBadge state={row.state} />,
    meta: [ownerOf(t, row), projectsOf(t, row)].join(", "),
    metaText: [ownerOf(t, row), projectsOf(t, row)].join(", "),
    data: { "credential-id": row.id },
  });

  return (
    <DataTable
      data={credentials}
      columns={columns}
      caption={caption}
      getRowId={(row) => String(row.id)}
      columnClassNames={NARROW_HIDDEN}
      testId="credentials-table"
      mobile={mobile}
    />
  );
}
