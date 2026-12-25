"use client";

import { useQuery } from "@tanstack/react-query";
import { Hammer, TriangleAlert, Waypoints } from "lucide-react";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";

import { StatePanel } from "@/components/states/states";
import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/api/browser";
import { COST_MODEL, type EntitySetup, estimateCost } from "@/lib/kg/entity-graph";
import { entitySetupQuery } from "@/lib/kg/entity-queries";
import { buildsHref } from "@/lib/kg/routes";

import { EntityModelForm } from "./entity-extraction";
import { useEntitySetupActions } from "./use-entity-setup";

export function EntitiesEmpty({ project, documents }: { project: string; documents: number | null }) {
  const t = useTranslations("kg.explorer.entities.empty");
  const tExtract = useTranslations("kg.explorer.entities.extraction");
  const format = useFormatter();
  const setup = useQuery(entitySetupQuery(browserApi, project));
  const state = setup.data ?? null;
  const { draft, payload, update, pickPreset, save, extract } = useEntitySetupActions(project, state);
  const usd = (value: number) =>
    format.number(value, { style: "currency", currency: "USD", maximumFractionDigits: value < 1 ? 3 : 2, minimumFractionDigits: 2 });
  const priceIn = Number.isFinite(Number(draft.priceIn)) && draft.priceIn.trim() !== "" ? Number(draft.priceIn) : COST_MODEL.priceIn;
  const priceOut = Number.isFinite(Number(draft.priceOut)) && draft.priceOut.trim() !== "" ? Number(draft.priceOut) : COST_MODEL.priceOut;
  const ceiling = Number.isFinite(Number(draft.maxCost)) && draft.maxCost.trim() !== "" ? Number(draft.maxCost) : COST_MODEL.ceiling;
  const cost = estimateCost(documents ?? 0, priceIn, priceOut);
  const presets = state?.presets ?? [];

  return (
    <StatePanel icon={Waypoints} title={t("title")} testId="kg-entities-empty" className="max-w-xl">
      <div className="flex w-full flex-col gap-4 text-left text-[13px] leading-5">
        <p className="text-center text-muted-foreground" data-testid="kg-entities-reason">
          {reasonOf(state, t)}
        </p>
        {state?.can_change ? (
          <EntityModelForm
            draft={draft}
            presets={presets}
            disabled={save.isPending || extract.isPending || state.building !== null}
            onChange={update}
            onPickPreset={pickPreset}
          />
        ) : null}
        <dl className="grid grid-cols-2 divide-x rounded-md border" data-testid="kg-entities-estimate">
          <div className="flex min-w-0 flex-col gap-0.5 px-3 py-2">
            <dt className="text-xs text-muted-foreground">{t("documents")}</dt>
            <dd className="text-[15px] font-semibold tabular-nums">{documents === null ? t("unknown") : format.number(documents)}</dd>
          </div>
          <div className="flex min-w-0 flex-col gap-0.5 px-3 py-2">
            <dt className="text-xs text-muted-foreground">{t("estimate")}</dt>
            <dd className="text-[15px] font-semibold tabular-nums">{documents === null ? t("unknown") : t("about", { cost: usd(cost.total) })}</dd>
          </div>
        </dl>
        <p className="text-xs text-muted-foreground">
          {t("basis", {
            perDocument: usd(cost.perDocument),
            model: draft.model.trim() || COST_MODEL.model,
            tokensOut: format.number(COST_MODEL.tokensOut),
            ceiling: usd(ceiling),
          })}
        </p>
        {state?.sink_problem ? (
          <div role="alert" className="flex gap-2 rounded-md border border-attention/30 bg-attention-soft px-3 py-2 text-xs" data-testid="kg-entities-sink">
            <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-attention" />
            <div className="flex min-w-0 flex-col gap-1">
              <p className="font-medium">{t("sinkTitle", { sink: state.sink ?? "" })}</p>
              <p className="break-words text-muted-foreground">{state.sink_problem}</p>
            </div>
          </div>
        ) : null}
        <div className="flex flex-col items-center gap-2">
          {state === null || state.building ? null : state.can_change ? (
            <div className="flex flex-wrap items-center justify-center gap-2">
              <Button
                type="button"
                variant="secondary"
                onClick={() => payload && save.mutate(payload)}
                busy={save.isPending}
                disabled={!payload || extract.isPending}
                data-testid="kg-entities-save"
              >
                {save.isPending ? tExtract("saving") : tExtract("save")}
              </Button>
              <Button
                type="button"
                onClick={() => extract.mutate(payload ?? {})}
                busy={extract.isPending}
                disabled={!payload || state.sink_problem !== null || save.isPending}
                data-testid="kg-entities-build"
              >
                <Hammer aria-hidden="true" />
                {state.step_on ? t("buildNow") : t("turnOn")}
              </Button>
            </div>
          ) : (
            <p className="text-center text-xs text-muted-foreground" data-testid="kg-entities-ask">
              {t("askWriter")}
            </p>
          )}
          <p className="text-center text-xs text-muted-foreground">
            {t.rich("howAfter", {
              link: (chunks) => (
                <Link href={buildsHref(project)} className="text-brand underline underline-offset-4 hover:text-brand-hover">
                  {chunks}
                </Link>
              ),
            })}
          </p>
        </div>
      </div>
    </StatePanel>
  );
}

function reasonOf(state: EntitySetup | null, t: ReturnType<typeof useTranslations<"kg.explorer.entities.empty">>): string {
  if (state?.building) return t("building", { id: state.building.id, status: state.building.status });
  if (state?.step_on) return t("reasonOn");
  return t("reason");
}
