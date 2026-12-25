"use client";

import { useQuery } from "@tanstack/react-query";
import { Hammer, SlidersHorizontal, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";
import { useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Switch } from "@/components/ui/switch";
import { browserApi } from "@/lib/api/browser";
import { COST_MODEL, type EntityModelPreset, type EntitySetup, estimateCost } from "@/lib/kg/entity-graph";
import { entitySetupQuery } from "@/lib/kg/entity-queries";
import { buildsHref } from "@/lib/kg/routes";

import { CUSTOM_PRESET, type EntityDraft, parseNonNegative, useEntitySetupActions } from "./use-entity-setup";

export function EntityModelForm({
  draft,
  presets,
  disabled,
  onChange,
  onPickPreset,
}: {
  draft: EntityDraft;
  presets: readonly EntityModelPreset[];
  disabled: boolean;
  onChange: (next: Partial<EntityDraft>) => void;
  onPickPreset: (value: string, presets: readonly EntityModelPreset[]) => void;
}) {
  const t = useTranslations("kg.explorer.entities.extraction");
  const format = useFormatter();
  const baseId = useId();
  const presetId = `${baseId}-preset`;
  const modelId = `${baseId}-model`;
  const priceInId = `${baseId}-price-in`;
  const priceOutId = `${baseId}-price-out`;
  const maxCostId = `${baseId}-max-cost`;
  const autoId = `${baseId}-auto`;
  const matched = presets.find((preset) => preset.model === draft.model.trim());
  const usd = (value: number) =>
    format.number(value, { style: "currency", currency: "USD", maximumFractionDigits: 3, minimumFractionDigits: 2 });
  const maxCost = parseNonNegative(draft.maxCost) ?? COST_MODEL.ceiling;

  return (
    <div className="flex flex-col gap-3" data-testid="kg-entity-model-form">
      {presets.length > 0 ? (
        <div className="flex flex-col gap-1">
          <label htmlFor={presetId} className="text-xs font-medium text-muted-foreground">
            {t("preset")}
          </label>
          <NativeSelect
            id={presetId}
            className="w-full"
            value={matched ? matched.model : CUSTOM_PRESET}
            disabled={disabled}
            onChange={(event) => onPickPreset(event.target.value, presets)}
            data-testid="kg-entity-preset"
          >
            {presets.map((preset) => (
              <NativeSelectOption key={preset.model} value={preset.model}>
                {`${preset.label} (${usd(preset.price_in)} / ${usd(preset.price_out)})`}
              </NativeSelectOption>
            ))}
            <NativeSelectOption value={CUSTOM_PRESET}>{t("custom")}</NativeSelectOption>
          </NativeSelect>
        </div>
      ) : null}

      <div className="flex flex-col gap-1">
        <label htmlFor={modelId} className="text-xs font-medium text-muted-foreground">
          {t("model")}
        </label>
        <Input
          id={modelId}
          value={draft.model}
          disabled={disabled}
          placeholder={t("modelPlaceholder")}
          className="font-mono text-xs md:text-xs"
          onChange={(event) => onChange({ model: event.target.value })}
          data-testid="kg-entity-model-input"
        />
      </div>

      <div className="grid grid-cols-3 gap-2">
        <div className="flex flex-col gap-1">
          <label htmlFor={priceInId} className="text-xs font-medium text-muted-foreground">
            {t("priceIn")}
          </label>
          <Input
            id={priceInId}
            type="number"
            min="0"
            step="0.01"
            value={draft.priceIn}
            disabled={disabled}
            className="tabular-nums"
            onChange={(event) => onChange({ priceIn: event.target.value })}
            data-testid="kg-entity-price-in"
          />
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={priceOutId} className="text-xs font-medium text-muted-foreground">
            {t("priceOut")}
          </label>
          <Input
            id={priceOutId}
            type="number"
            min="0"
            step="0.01"
            value={draft.priceOut}
            disabled={disabled}
            className="tabular-nums"
            onChange={(event) => onChange({ priceOut: event.target.value })}
            data-testid="kg-entity-price-out"
          />
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={maxCostId} className="text-xs font-medium text-muted-foreground">
            {t("maxCost")}
          </label>
          <Input
            id={maxCostId}
            type="number"
            min="0"
            step="0.5"
            value={draft.maxCost}
            disabled={disabled}
            className="tabular-nums"
            onChange={(event) => onChange({ maxCost: event.target.value })}
            data-testid="kg-entity-max-cost"
          />
        </div>
      </div>

      <div className="flex items-center justify-between gap-3 rounded-md border bg-muted/40 px-3 py-2">
        <div className="min-w-0 flex-1">
          <label htmlFor={autoId} className="block cursor-pointer text-xs font-medium text-foreground">
            {t("auto")}
          </label>
          <p className="text-xs text-muted-foreground">
            {draft.manual ? t("manualNote") : t("autoNote", { ceiling: usd(maxCost) })}
          </p>
        </div>
        <Switch
          id={autoId}
          checked={!draft.manual}
          disabled={disabled}
          onCheckedChange={(checked) => onChange({ manual: !checked })}
          data-testid="kg-entity-auto-switch"
        />
      </div>
    </div>
  );
}

function shortModelLabel(state: EntitySetup | null): string {
  const model = state?.model;
  if (!model) return "";
  const preset = state?.presets?.find((item) => item.model === model);
  if (preset) return preset.label;
  const parts = model.split("/");
  return parts[parts.length - 1] || model;
}

export function EntityExtractionTrigger({ project, documents }: { project: string; documents: number | null }) {
  const t = useTranslations("kg.explorer.entities.extraction");
  const tEmpty = useTranslations("kg.explorer.entities.empty");
  const format = useFormatter();
  const [open, setOpen] = useState(false);
  const setup = useQuery(entitySetupQuery(browserApi, project));
  const state = setup.data ?? null;
  const { draft, payload, update, reset, pickPreset, save, extract } = useEntitySetupActions(project, state);
  const label = shortModelLabel(state);
  const presets = state?.presets ?? [];
  const priceIn = parseNonNegative(draft.priceIn) ?? COST_MODEL.priceIn;
  const priceOut = parseNonNegative(draft.priceOut) ?? COST_MODEL.priceOut;
  const maxCost = parseNonNegative(draft.maxCost) ?? COST_MODEL.ceiling;
  const cost = estimateCost(documents ?? 0, priceIn, priceOut);
  const usd = (value: number) =>
    format.number(value, { style: "currency", currency: "USD", maximumFractionDigits: value < 1 ? 3 : 2, minimumFractionDigits: 2 });

  const handleOpenChange = (next: boolean) => {
    if (!next) reset();
    setOpen(next);
  };

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-sm border bg-card px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none max-md:h-11"
        data-testid="kg-entity-config-open"
      >
        {state?.building ? (
          <span className="relative inline-flex size-2 rounded-full bg-running" aria-hidden="true">
            <span className="absolute inset-0 animate-live-ping rounded-full bg-running" />
          </span>
        ) : (
          <SlidersHorizontal className="size-3.5 text-muted-foreground" aria-hidden="true" />
        )}
        <span>{label || t("open")}</span>
        {state ? (
          <span className="text-fg-subtle">{state.manual ? t("manualMode") : t("autoMode")}</span>
        ) : null}
      </button>

      <Dialog open={open} onOpenChange={handleOpenChange}>
        <DialogContent className="sm:max-w-lg" data-testid="kg-entity-config-dialog">
          <DialogHeader>
            <DialogTitle>{t("title")}</DialogTitle>
          </DialogHeader>

          <EntityModelForm
            draft={draft}
            presets={presets}
            disabled={!state?.can_change || save.isPending || extract.isPending}
            onChange={update}
            onPickPreset={pickPreset}
          />

          {documents !== null ? (
            <p className="text-xs text-muted-foreground" data-testid="kg-entity-dialog-estimate">
              {t("costLine", {
                cost: usd(cost.total),
                documents: format.number(documents),
                perDocument: usd(cost.perDocument),
                ceiling: usd(maxCost),
              })}
            </p>
          ) : null}

          {state?.sink_problem ? (
            <div role="alert" className="flex gap-2 rounded-md border border-attention/30 bg-attention-soft px-3 py-2 text-xs">
              <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-attention" />
              <div className="flex min-w-0 flex-col gap-1">
                <p className="font-medium">{tEmpty("sinkTitle", { sink: state.sink ?? "" })}</p>
                <p className="break-words text-muted-foreground">{state.sink_problem}</p>
              </div>
            </div>
          ) : null}

          {state?.building ? (
            <p className="text-xs text-muted-foreground" data-testid="kg-entity-dialog-building">
              {tEmpty("building", { id: state.building.id, status: state.building.status })}{" "}
              <Link href={buildsHref(project)} className="text-brand underline underline-offset-4 hover:text-brand-hover">
                Builds
              </Link>
            </p>
          ) : null}

          <DialogFooter>
            {state?.can_change ? (
              <>
                <Button
                  type="button"
                  variant="secondary"
                  busy={save.isPending}
                  disabled={!payload || extract.isPending}
                  onClick={() => payload && save.mutate(payload)}
                  data-testid="kg-entity-save"
                >
                  {save.isPending ? t("saving") : t("save")}
                </Button>
                <Button
                  type="button"
                  busy={extract.isPending}
                  disabled={!payload || state.sink_problem !== null || state.building !== null || save.isPending}
                  onClick={() => payload && extract.mutate(payload)}
                  data-testid="kg-entity-extract"
                >
                  <Hammer aria-hidden="true" />
                  {extract.isPending ? t("extracting") : t("extractNow")}
                </Button>
              </>
            ) : (
              <p className="text-xs text-muted-foreground">{t("readOnly")}</p>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
