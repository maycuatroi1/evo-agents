"use client";

import { Filter, X } from "lucide-react";
import { useTranslations } from "next-intl";
import { type FormEvent, type ReactNode, useState } from "react";

import { FilterSheet } from "@/components/data/filter-sheet";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { useIsMobile } from "@/hooks/use-mobile";
import { cn } from "@/lib/utils";

import { PAGE_SIZES } from "./data";

export function FilterBar({
  label,
  onApply,
  onClear,
  canClear,
  active,
  resetKey,
  children,
  footer,
  note,
  count,
  testId,
}: {
  label: string;
  onApply: (form: FormData) => boolean | void;
  onClear: () => void;
  canClear: boolean;
  active: number;
  resetKey: string;
  children: ReactNode;
  footer?: ReactNode;
  note?: ReactNode;
  count?: ReactNode;
  testId: string;
}) {
  const t = useTranslations("admin.filters");
  const phone = useIsMobile();
  const [open, setOpen] = useState(false);
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (onApply(new FormData(event.currentTarget)) !== false) setOpen(false);
  };
  const countLine = count ? (
    <p aria-live="polite" className="text-xs leading-4 text-fg-subtle tabular-nums" data-testid={`${testId}-count`}>
      {count}
    </p>
  ) : null;

  if (phone) {
    return (
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b px-4 py-3">
        <FilterSheet
          active={active}
          summary={count}
          onClear={onClear}
          open={open}
          onOpenChange={setOpen}
          form={{ label, onSubmit: submit, resetKey, testId }}
          testId={`${testId}-sheet`}
        >
          {children}
          {footer}
          {note ? <div className="text-xs leading-4 text-fg-subtle">{note}</div> : null}
        </FilterSheet>
        <div className="ml-auto">{countLine}</div>
      </div>
    );
  }
  return (
    <form
      key={resetKey}
      role="search"
      aria-label={label}
      onSubmit={submit}
      noValidate
      className="flex flex-col gap-2 border-b px-4 py-3"
      data-testid={testId}
    >
      <div className="flex flex-wrap items-end gap-x-3 gap-y-3">
        {children}
        <div className="flex items-center gap-2">
          <Button type="submit" variant="secondary" data-testid={`${testId}-apply`}>
            <Filter aria-hidden="true" />
            {t("apply")}
          </Button>
          {canClear ? (
            <Button type="button" variant="ghost" onClick={onClear}>
              <X aria-hidden="true" />
              {t("clear")}
            </Button>
          ) : null}
        </div>
        {footer || count ? (
          <div className="ml-auto flex flex-wrap items-center gap-x-4 gap-y-2">
            {footer}
            {countLine}
          </div>
        ) : null}
      </div>
      {note ? <div className="text-xs leading-4 text-fg-subtle">{note}</div> : null}
    </form>
  );
}

export function FilterField({
  id,
  label,
  error,
  hint,
  className,
  children,
}: {
  id: string;
  label: string;
  error?: string | null;
  hint?: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <div className={cn("flex w-full min-w-0 flex-col gap-1 md:w-44", className)}>
      <Label htmlFor={id} className="text-xs font-medium text-muted-foreground">
        {label}
      </Label>
      {children}
      {hint ? (
        <p id={`${id}-hint`} className="text-xs text-fg-subtle">
          {hint}
        </p>
      ) : null}
      {error ? (
        <p id={`${id}-error`} className="text-xs font-medium text-danger" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}

export const FILTER_INPUT = "h-8 max-md:h-11";
export const FILTER_SELECT = "w-full";

export function describedBy(id: string, hint: boolean, error: string | null | undefined): string | undefined {
  return [hint ? `${id}-hint` : "", error ? `${id}-error` : ""].filter(Boolean).join(" ") || undefined;
}

export function field(form: FormData, name: string): string {
  const value = form.get(name);
  return typeof value === "string" ? value.trim() : "";
}

export function PageSizeField({ id, value }: { id: string; value: number }) {
  const t = useTranslations("admin.filters");
  return (
    <div className="flex items-center gap-2 max-md:justify-between">
      <Label htmlFor={id} className="text-xs font-normal text-muted-foreground max-md:text-[13px] max-md:font-medium max-md:text-foreground">
        {t("pageSize")}
      </Label>
      <NativeSelect id={id} name="limit" defaultValue={String(value)} className="max-md:w-28">
        {PAGE_SIZES.map((size) => (
          <NativeSelectOption key={size} value={String(size)}>
            {size}
          </NativeSelectOption>
        ))}
      </NativeSelect>
    </div>
  );
}
