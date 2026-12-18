"use client";

import { CircleAlert } from "lucide-react";
import { useTranslations } from "next-intl";
import { useId } from "react";

import { Segmented } from "@/components/data/segmented";
import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";

import { SECRET_KINDS } from "./queries";
import type { SecretFilters as Filters } from "./secret-rows";

export function SecretFilters({
  filters,
  projects,
  onChange,
}: {
  filters: Filters;
  projects: string[];
  onChange: (filters: Filters) => void;
}) {
  const t = useTranslations("secrets");
  const id = useId();
  const kinds = [
    { value: "all" as const, label: t("filters.allKinds"), testId: "secrets-filter-kind-all" },
    ...SECRET_KINDS.map((kind) => ({ value: kind, label: t(`kind.${kind}`), testId: `secrets-filter-kind-${kind}` })),
  ];
  return (
    <div role="search" aria-label={t("filters.label")} className="flex flex-wrap items-center gap-3" data-testid="secrets-filters">
      <Segmented label={t("filters.kind")} value={filters.kind} options={kinds} onChange={(kind) => onChange({ ...filters, kind })} />
      <label htmlFor={`${id}-project`} className="sr-only">
        {t("filters.project")}
      </label>
      <NativeSelect
        id={`${id}-project`}
        value={filters.project}
        onChange={(event) => onChange({ ...filters, project: event.target.value })}
        data-testid="secrets-filter-project"
      >
        <NativeSelectOption value="">{t("filters.allProjects")}</NativeSelectOption>
        {projects.map((project) => (
          <NativeSelectOption key={project} value={project}>
            {project}
          </NativeSelectOption>
        ))}
      </NativeSelect>
      <Button
        type="button"
        variant={filters.needsValue ? "secondary" : "outline"}
        size="sm"
        aria-pressed={filters.needsValue}
        onClick={() => onChange({ ...filters, needsValue: !filters.needsValue })}
        data-testid="secrets-filter-needs-value"
      >
        <CircleAlert aria-hidden="true" />
        {t("filters.needsValue")}
      </Button>
    </div>
  );
}
