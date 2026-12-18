"use client";

import { Plus } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { DataCard } from "@/components/data/data-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

import type { Actions } from "./account-columns";
import { preloadLogin } from "./login-lazy";
import { ModelTable } from "./model-table";
import { cardName, type ProviderCardData } from "./provider-cards";
import { ProviderMark } from "./provider-mark";
import { hostOf } from "./provider-model";

const MODELS_SHOWN = 12;

export function ProviderCard({
  card,
  shared,
  now,
  onAdd,
  ...actions
}: { card: ProviderCardData; shared: Set<string>; now: number; onAdd: (card: ProviderCardData) => void } & Actions) {
  const t = useTranslations("accounts.provider.card");
  const [expanded, setExpanded] = useState(false);
  const name = cardName(card);
  const titleId = `provider-card-${card.id}`;
  const modelsId = `provider-card-${card.id}-models`;
  const first = card.accounts[0];
  const key = card.keys.values().next().value;
  const host = key ? hostOf(key.base_url) : (first?.gateway?.base_url_host ?? null);
  const format = key?.api_format ?? first?.gateway?.api_format ?? null;
  const login = card.id === "claude";
  const collapsible = card.models.length > MODELS_SHOWN + 1;
  const shown = collapsible && !expanded ? card.models.slice(0, MODELS_SHOWN) : card.models;
  const more = card.models.length - shown.length;
  return (
    <section aria-labelledby={titleId} data-testid="provider-card" data-provider-id={card.id} className="min-w-0">
      <DataCard
        toolbar={
          <header className="flex flex-wrap items-start gap-3 border-b px-4 py-3">
            <ProviderMark id={card.id} entry={card.entry} />
            <div className="flex min-w-0 flex-1 flex-col gap-1">
              <div className="flex flex-wrap items-center gap-2">
                <h3 id={titleId} className="text-[15px] leading-[22px] font-semibold [overflow-wrap:anywhere]">
                  {name}
                </h3>
                <Badge variant="secondary" data-testid="provider-card-count">
                  {t(login ? "accounts" : "keys", { count: card.accounts.length })}
                </Badge>
              </div>
              <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-muted">
                {login ? (
                  <span data-testid="provider-card-host">{t("login")}</span>
                ) : host ? (
                  <span className="font-mono [overflow-wrap:anywhere]" data-testid="provider-card-host">
                    {host}
                  </span>
                ) : (
                  <span data-testid="provider-card-host">{t("envKey")}</span>
                )}
                {format ? (
                  <span data-testid="provider-card-format">
                    <span className="sr-only">{t("format")}: </span>
                    <Badge variant="outline" className="font-mono">
                      {format}
                    </Badge>
                  </span>
                ) : null}
              </p>
            </div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => onAdd(card)}
              onPointerEnter={login ? preloadLogin : undefined}
              onFocus={login ? preloadLogin : undefined}
              aria-label={login ? t("addAccount") : t("addLabel", { name })}
              data-testid="provider-card-add"
            >
              <Plus aria-hidden="true" />
              {login ? t("addAccount") : t("add")}
            </Button>
          </header>
        }
        footer={
          card.models.length > 0 ? (
            <div className="flex flex-col items-start gap-1.5 py-1" data-testid="provider-card-models">
              <h4 className="text-xs font-medium text-fg-muted">{t("models", { count: card.models.length })}</h4>
              <ul id={modelsId} className="flex w-full flex-wrap gap-1.5">
                {shown.map((model) => (
                  <li key={model}>
                    <Badge variant="outline" className="max-w-full font-mono [overflow-wrap:anywhere] whitespace-normal" data-testid="provider-card-model">
                      {model}
                    </Badge>
                  </li>
                ))}
              </ul>
              {collapsible ? (
                <Button
                  type="button"
                  variant="link"
                  size="sm"
                  className="h-auto min-h-6 px-0 text-xs max-md:min-h-11"
                  aria-expanded={expanded}
                  aria-controls={modelsId}
                  onClick={() => setExpanded((open) => !open)}
                  data-testid="provider-card-models-toggle"
                >
                  {expanded ? t("showLess") : t("moreModels", { count: more })}
                </Button>
              ) : null}
            </div>
          ) : login ? (
            <p className="py-1 text-xs text-fg-muted" data-testid="provider-card-models">
              {t("loginModels")}
            </p>
          ) : null
        }
      >
        <ModelTable accounts={card.accounts} shared={shared} now={now} caption={t("caption", { name })} {...actions} />
      </DataCard>
    </section>
  );
}
