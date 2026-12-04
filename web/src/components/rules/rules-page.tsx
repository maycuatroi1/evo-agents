"use client";

import { CircleCheck, CircleDot, CircleMinus, ScrollText } from "lucide-react";
import { useTranslations } from "next-intl";
import { useMemo, useState } from "react";

import { DataCard, DataToolbar } from "@/components/data/data-card";
import { CellMain, DataTable, dataTableColumns } from "@/components/data/data-table";
import { FacetGroup } from "@/components/data/facet-group";
import { Identifier } from "@/components/data/identifier";
import { PageHeader } from "@/components/shell/page-header";
import { QueryView, useHubQuery } from "@/components/states/query-view";
import { EmptyState, NoResults, TableSkeleton } from "@/components/states/states";
import { type StatusLook, StatusPill } from "@/components/status/status-badge";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";
import { RULE_STATUSES, type Rule, type RuleStatus, rulesQuery, scopeText } from "@/lib/rule-queries";

/** A rule's status as a pill: active green, proposed neutral (it waits for a person), retired an outline. */
const RULE_LOOKS: Record<RuleStatus, StatusLook> = {
  active: { tone: "success", icon: CircleCheck },
  proposed: { tone: "neutral", icon: CircleDot },
  retired: { tone: "outline", icon: CircleMinus },
};

const NARROW_HIDDEN = { scope: "hidden md:table-cell", recurrences: "hidden sm:table-cell" };

function RuleStatusBadge({ status }: { status: RuleStatus }) {
  const t = useTranslations("rules.status");
  return <StatusPill look={RULE_LOOKS[status]} label={t(status)} data-status={status} data-testid="rule-status" />;
}

/** The rules as one table: each rule's code and content, its scope, status and recurrences. */
function RulesTable({ project, rules }: { project: string; rules: Rule[] }) {
  const t = useTranslations("rules");
  const columns = useMemo(() => {
    const helper = dataTableColumns<Rule>();
    return helper.columns([
      helper.accessor("content", {
        id: "rule",
        header: () => t("columns.rule"),
        meta: { primary: true },
        enableSorting: false,
        cell: (info) => {
          const rule = info.row.original;
          return (
            <CellMain>
              <Identifier value={rule.code} className="shrink-0" />
              <span className="truncate" title={rule.content} data-testid="rule-content" data-rule={rule.code}>
                {rule.content}
              </span>
            </CellMain>
          );
        },
      }),
      helper.accessor((row) => scopeText(row), {
        id: "scope",
        header: () => t("columns.scope"),
        enableSorting: false,
        cell: (info) => <span className="font-mono text-xs whitespace-nowrap">{info.getValue()}</span>,
      }),
      helper.accessor("status", {
        header: () => t("columns.status"),
        enableSorting: false,
        cell: (info) => <RuleStatusBadge status={info.getValue()} />,
      }),
      helper.accessor("recurrences", {
        header: () => t("columns.recurrences"),
        enableSorting: false,
        meta: { numeric: true },
        cell: (info) => <span className="tabular-nums">{info.getValue()}</span>,
      }),
    ]);
  }, [t]);
  return (
    <DataTable
      data={rules}
      columns={columns}
      caption={t("caption", { project })}
      getRowId={(rule) => rule.code}
      columnClassNames={NARROW_HIDDEN}
      testId="rules-table"
      mobile={(rule) => ({
        title: rule.content,
        titleText: rule.content,
        tags: <Identifier value={rule.code} />,
        status: <RuleStatusBadge status={rule.status} />,
        meta: t("mobileMeta", { scope: scopeText(rule), count: rule.recurrences }),
        data: { rule: rule.code },
      })}
    />
  );
}

function Rules({ project, rules }: { project: string; rules: Rule[] }) {
  const t = useTranslations("rules");
  const words = useTranslations("rules.status");
  const [status, setStatus] = useState<RuleStatus | null>(null);
  if (rules.length === 0) {
    return (
      <EmptyState icon={ScrollText} title={t("emptyTitle")} testId="rules-empty">
        <code className="rounded-xs bg-muted px-2 py-1 font-mono text-xs text-foreground">evo-agents hub rule set</code>
      </EmptyState>
    );
  }
  const shown = status ? rules.filter((rule) => rule.status === status) : rules;
  const options = [
    { value: null, label: t("all"), count: rules.length },
    ...RULE_STATUSES.map((value) => ({
      value,
      label: words(value),
      icon: RULE_LOOKS[value].icon,
      count: rules.filter((rule) => rule.status === value).length,
    })),
  ];
  return (
    <DataCard
      testId="rules-card"
      toolbar={
        <DataToolbar label={t("search")} count={t("count", { count: shown.length })} countTestId="rules-count">
          <FacetGroup
            label={t("statusLabel")}
            options={options}
            selected={status}
            onSelect={(value) => setStatus(value as RuleStatus | null)}
            countLabel={(count) => t("count", { count })}
            testId="rule-statuses"
          />
        </DataToolbar>
      }
    >
      {shown.length === 0 && status ? (
        <NoResults title={t("noMatch")} filters={[{ label: t("statusLabel"), value: words(status) }]} onClear={() => setStatus(null)} />
      ) : (
        <RulesTable project={project} rules={shown} />
      )}
    </DataCard>
  );
}

/**
 * The rules a member sees in a project (/p/{project}/rules): the project's and repos' rules and their own personal
 * ones, active first, filtered by status. They are written with `evo-agents hub rule set|accept|retire`.
 */
export function RulesPage({ project, initialError }: { project: string; initialError: ApiErrorInfo | null }) {
  const t = useTranslations("rules");
  const state = useHubQuery(rulesQuery(browserApi, project), initialError);
  return (
    <div className="flex min-w-0 flex-col gap-6" data-testid="rules-page">
      <PageHeader title={t("title")} />
      <QueryView state={state} loading={<TableSkeleton rows={3} toolbar />}>
        {(rules) => <Rules project={project} rules={rules} />}
      </QueryView>
    </div>
  );
}
