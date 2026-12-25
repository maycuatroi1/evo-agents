"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import { notify } from "@/components/feedback/toast";
import { browserApi } from "@/lib/api/browser";
import { call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import { isApiError } from "@/lib/api/errors";
import { COST_MODEL, type EntityModelPreset, type EntitySetup } from "@/lib/kg/entity-graph";
import { entityKeys } from "@/lib/kg/entity-queries";

export const CUSTOM_PRESET = "__custom__";

export type EntityDraft = {
  model: string;
  priceIn: string;
  priceOut: string;
  maxCost: string;
  manual: boolean;
};

export type EntityConfigPayload = {
  model: string;
  price_in: number;
  price_out: number;
  max_cost: number;
  manual: boolean;
};

export function parseNonNegative(raw: string): number | null {
  const text = raw.trim();
  if (!text) return null;
  const value = Number(text);
  return Number.isFinite(value) && value >= 0 ? value : null;
}

export function draftFromSetup(state: EntitySetup | null): EntityDraft {
  return {
    model: state?.model ?? COST_MODEL.model,
    priceIn: String(state?.price_in ?? COST_MODEL.priceIn),
    priceOut: String(state?.price_out ?? COST_MODEL.priceOut),
    maxCost: String(state?.max_cost ?? COST_MODEL.ceiling),
    manual: state?.manual ?? true,
  };
}

export function payloadFromDraft(draft: EntityDraft): EntityConfigPayload | null {
  const model = draft.model.trim();
  const price_in = parseNonNegative(draft.priceIn);
  const price_out = parseNonNegative(draft.priceOut);
  const max_cost = parseNonNegative(draft.maxCost);
  if (!model || price_in === null || price_out === null || max_cost === null) return null;
  return { model, price_in, price_out, max_cost, manual: draft.manual };
}

export function useEntitySetupActions(project: string, state: EntitySetup | null) {
  const tEmpty = useTranslations("kg.explorer.entities.empty");
  const tExtract = useTranslations("kg.explorer.entities.extraction");
  const client = useQueryClient();
  const [patch, setPatch] = useState<Partial<EntityDraft>>({});
  const draft: EntityDraft = { ...draftFromSetup(state), ...patch };
  const payload = payloadFromDraft(draft);
  const building = state?.building?.id ?? null;
  const seen = useRef<number | null>(null);
  useEffect(() => {
    if (seen.current !== null && building === null) void client.invalidateQueries({ queryKey: ["kg", project] });
    seen.current = building;
  }, [building, client, project]);

  const save = useMutation({
    mutationFn: async (body: EntityConfigPayload) =>
      call(
        browserApi().PUT("/v1/kg/{project}/entities/setup", {
          params: { path: { project } },
          body,
          headers: await csrfHeaders(browserApi()),
        }),
      ),
    onSuccess: (next) => {
      client.setQueryData(entityKeys.setup(project), next);
      setPatch({});
      notify({ tone: "success", text: tExtract("saved") });
    },
    onError: (error) =>
      notify({
        tone: "error",
        text: tExtract("saveFailed"),
        detail: isApiError(error) ? error.info.message : null,
        requestId: isApiError(error) ? error.info.requestId : null,
      }),
  });

  const extract = useMutation({
    mutationFn: async (body: EntityConfigPayload | Record<string, never>) =>
      call(
        browserApi().POST("/v1/kg/{project}/entities/setup", {
          params: { path: { project } },
          body,
          headers: await csrfHeaders(browserApi()),
        }),
      ),
    onSuccess: (next) => {
      client.setQueryData(entityKeys.setup(project), next);
      setPatch({});
      if (next.building) notify({ tone: "success", text: tEmpty("queued", { id: next.building.id }) });
    },
    onError: (error) =>
      notify({
        tone: "error",
        text: tEmpty("failed"),
        detail: isApiError(error) ? error.info.message : null,
        requestId: isApiError(error) ? error.info.requestId : null,
      }),
  });

  const update = (next: Partial<EntityDraft>) => setPatch((now) => ({ ...now, ...next }));
  const reset = () => setPatch({});
  const pickPreset = (value: string, presets: readonly EntityModelPreset[]) => {
    if (value === CUSTOM_PRESET) return;
    const found = presets.find((preset) => preset.model === value);
    if (!found) return;
    update({ model: found.model, priceIn: String(found.price_in), priceOut: String(found.price_out) });
  };

  return { draft, payload, update, reset, pickPreset, save, extract };
}
