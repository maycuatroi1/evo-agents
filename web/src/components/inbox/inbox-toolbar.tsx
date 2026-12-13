"use client";

import { Bell, Bot, Lightbulb, MessageCircleQuestionMark, Signpost, UserRound, X } from "lucide-react";
import { useTranslations } from "next-intl";

import { FacetGroup } from "@/components/data/facet-group";
import { ToolbarField, ToolbarFilters } from "@/components/data/filter-sheet";
import { SearchField } from "@/components/data/search-field";
import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";

import { type InboxFilters, isInboxKind, MAX_QUERY_CHARS, NO_FILTERS } from "./model";

export function InboxToolbar({
  filters,
  projects,
  onChange,
}: {
  filters: InboxFilters;
  projects: readonly string[];
  onChange: (next: InboxFilters) => void;
}) {
  const t = useTranslations("inbox");
  const active = [filters.unread, filters.kind, filters.project, filters.handler].filter(Boolean).length;
  const names = [...new Set([...projects, ...(filters.project ? [filters.project] : [])])].sort();
  return (
    <div className="flex flex-col gap-2" role="search" aria-label={t("filters.label")} data-testid="inbox-filters">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <SearchField
          value={filters.q}
          onCommit={(q) => onChange({ ...filters, q, page: 1 })}
          label={t("filters.search")}
          placeholder={t("filters.searchPlaceholder")}
          clearLabel={t("filters.clearSearch")}
          maxLength={MAX_QUERY_CHARS}
          className="sm:w-64 max-md:flex-1"
          testId="inbox-search"
        />
        <ToolbarFilters
          active={active}
          onClear={() => onChange({ ...NO_FILTERS, q: filters.q, run: filters.run, decision: filters.decision, proposal: filters.proposal })}
          testId="inbox-filter-sheet"
        >
          <FacetGroup
            label={t("filters.show")}
            options={[
              { value: null, label: t("filters.everything") },
              { value: "unread", label: t("filters.unread") },
            ]}
            selected={filters.unread ? "unread" : null}
            onSelect={(value) => onChange({ ...filters, unread: value === "unread", page: 1 })}
            countLabel={(n) => t("count", { count: n })}
            testId="inbox-facet-unread"
          />
          <FacetGroup
            label={t("filters.kind")}
            options={[
              { value: null, label: t("filters.allKinds") },
              { value: "decision", label: t("filters.decisions"), icon: MessageCircleQuestionMark },
              { value: "notice", label: t("filters.notices"), icon: Bell },
              { value: "proposal", label: t("filters.proposals"), icon: Lightbulb },
              { value: "item", label: t("filters.items"), icon: Signpost },
            ]}
            selected={filters.kind}
            onSelect={(value) =>
              onChange({ ...filters, kind: isInboxKind(value) ? value : null, page: 1 })
            }
            countLabel={(n) => t("count", { count: n })}
            testId="inbox-facet-kind"
          />
          <FacetGroup
            label={t("filters.handler")}
            options={[
              { value: null, label: t("filters.anyHandler") },
              { value: "ops", label: t("filters.byOrchestrator"), icon: Bot },
              { value: "person", label: t("filters.byPerson"), icon: UserRound },
            ]}
            selected={filters.handler}
            onSelect={(value) => onChange({ ...filters, handler: value === "ops" || value === "person" ? value : null, page: 1 })}
            countLabel={(n) => t("count", { count: n })}
            testId="inbox-facet-handler"
          />
          {names.length > 1 || filters.project !== null ? (
            <ToolbarField label={t("filters.project")}>
              {(id) => (
                <NativeSelect
                  id={id}
                  size="sm"
                  className="max-md:w-full"
                  value={filters.project ?? ""}
                  onChange={(event) => onChange({ ...filters, project: event.target.value || null, page: 1 })}
                  data-testid="inbox-facet-project"
                >
                  <NativeSelectOption value="">{t("filters.allProjects")}</NativeSelectOption>
                  {names.map((name) => (
                    <NativeSelectOption key={name} value={name}>
                      {name}
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
              )}
            </ToolbarField>
          ) : null}
        </ToolbarFilters>
      </div>
      {filters.run !== null ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="border-brand bg-surface-selected font-semibold"
            aria-label={t("filters.clearRun", { id: filters.run })}
            onClick={() => onChange({ ...filters, run: null, page: 1 })}
            data-testid="inbox-run-filter"
          >
            {t("filters.run", { id: filters.run })}
            <X aria-hidden="true" />
          </Button>
        </div>
      ) : null}
    </div>
  );
}
