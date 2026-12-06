"use client";

import { ListFilter, X } from "lucide-react";
import { useTranslations } from "next-intl";
import { createContext, type FormEvent, type ReactNode, useContext, useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import {
  Sheet,
  SheetClose,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { useIsMobile } from "@/hooks/use-mobile";
import { cn } from "@/lib/utils";

const InFilterSheet = createContext(false);

export function useInFilterSheet(): boolean {
  return useContext(InFilterSheet);
}

export type FilterSheetForm = {
  label: string;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
  resetKey?: string;
  testId?: string;
};

type FilterSheetProps = {
  active: number;
  summary?: ReactNode;
  onClear: () => void;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  form?: FilterSheetForm;
  testId?: string;
  children: ReactNode;
};

export function FilterSheet({ active, summary, onClear, open, onOpenChange, form, testId, children }: FilterSheetProps) {
  const t = useTranslations("table.filters");
  const tAdmin = useTranslations("admin.filters");
  const [ownOpen, setOwnOpen] = useState(false);
  const shown = open ?? ownOpen;
  const setShown = onOpenChange ?? setOwnOpen;

  const clear = () => {
    onClear();
    setShown(false);
  };
  const body = (
    <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto overscroll-contain px-4 py-4">
      <InFilterSheet.Provider value>{children}</InFilterSheet.Provider>
    </div>
  );
  const foot = (
    <SheetFooter className="mt-0 shrink-0 flex-row flex-wrap items-center gap-2 border-t px-4 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
      {summary ? (
        <p aria-live="polite" className="mr-auto min-w-0 text-xs leading-4 text-fg-subtle tabular-nums" data-testid="filter-sheet-summary">
          {summary}
        </p>
      ) : null}
      <div className="ml-auto flex items-center gap-2">
        {active > 0 ? (
          <Button type="button" variant="ghost" onClick={clear} data-testid="filter-sheet-clear">
            <X aria-hidden="true" />
            {t("clear")}
          </Button>
        ) : null}
        {form ? (
          <Button type="submit" data-testid={form.testId ? `${form.testId}-apply` : "filter-sheet-apply"}>
            <ListFilter aria-hidden="true" />
            {tAdmin("apply")}
          </Button>
        ) : (
          <SheetClose asChild>
            <Button type="button" data-testid="filter-sheet-done">
              {t("done")}
            </Button>
          </SheetClose>
        )}
      </div>
    </SheetFooter>
  );

  return (
    <Sheet open={shown} onOpenChange={setShown}>
      <SheetTrigger asChild>
        <Button
          type="button"
          variant="secondary"
          className={cn("shrink-0", active > 0 && "border-brand bg-surface-selected font-semibold text-foreground")}
          data-testid={testId ? `${testId}-open` : "filter-sheet-open"}
          data-active={active}
        >
          <ListFilter aria-hidden="true" />
          {active > 0 ? t("buttonActive", { count: active }) : t("button")}
        </Button>
      </SheetTrigger>
      <SheetContent
        side="bottom"
        showCloseButton={false}
        className="max-h-[85svh] gap-0 rounded-t-lg p-0"
        data-testid={testId ?? "filter-sheet"}
      >
        <div className="flex h-13 shrink-0 items-center gap-2 border-b px-4">
          <SheetTitle className="text-[15px] leading-[22px] font-semibold">{t("title")}</SheetTitle>
          <SheetDescription className="sr-only">{form ? t("descriptionForm") : t("description")}</SheetDescription>
          <SheetClose asChild>
            <Button type="button" variant="ghost" size="icon" className="ml-auto" aria-label={t("close")}>
              <X aria-hidden="true" />
            </Button>
          </SheetClose>
        </div>
        {form ? (
          <form
            key={form.resetKey}
            role="search"
            aria-label={form.label}
            noValidate
            onSubmit={form.onSubmit}
            className="flex min-h-0 flex-1 flex-col"
            data-testid={form.testId}
          >
            {body}
            {foot}
          </form>
        ) : (
          <>
            {body}
            {foot}
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}

export function ToolbarFilters(props: Omit<FilterSheetProps, "form" | "open" | "onOpenChange">) {
  const phone = useIsMobile();
  if (!phone) return <>{props.children}</>;
  return <FilterSheet {...props} />;
}

export function ToolbarField({ label, children }: { label: string; children: (id: string) => ReactNode }) {
  const id = useId();
  const inSheet = useInFilterSheet();
  return (
    <div className={cn("flex min-w-0 flex-col gap-2", !inSheet && "contents")}>
      <Label htmlFor={id} className={inSheet ? "text-[13px] leading-[18px] font-medium text-foreground" : "sr-only"}>
        {label}
      </Label>
      {children(id)}
    </div>
  );
}
