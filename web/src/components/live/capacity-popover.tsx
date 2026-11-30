"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";
import { useId } from "react";

import { Meter, METER_TEXT } from "@/components/data/meter";
import LOGO_FILES from "@/components/data/provider-logos.json";
import { weeklyPace } from "@/components/data/usage-model";
import { PopoverContent } from "@/components/ui/popover";
import { cn } from "@/lib/utils";

import { type CapacityPool, type CapacityWindow, exhausted, peak, providerName, reportAge, toneOf } from "./capacity-model";
import { untilReset } from "./capacity-text";

const LOGOS: Readonly<Record<string, string>> = LOGO_FILES;

function Logo({ provider }: { provider: string }) {
  const file = LOGOS[provider];
  return (
    <span aria-hidden="true" className="inline-flex size-6 shrink-0 items-center justify-center rounded-[6px] border bg-white">
      {file ? (
        // eslint-disable-next-line @next/next/no-img-element -- a small static file of public/, nothing to optimise
        <img src={`/provider-logos/${file}`} alt="" width={16} height={16} loading="lazy" decoding="async" />
      ) : (
        <span className="text-[10px] font-semibold text-neutral-700">{providerName(provider).slice(0, 2)}</span>
      )}
    </span>
  );
}

function Row({ name, window, now, weekly }: { name: string; window: CapacityWindow | null; now: number; weekly: boolean }) {
  const t = useTranslations("live.capacity");
  const id = useId();
  if (!window) {
    return (
      <div className="flex items-baseline justify-between gap-2 text-xs text-fg-subtle">
        <span>{name}</span>
        <span>{t("notReported")}</span>
      </div>
    );
  }
  const tone = toneOf(window.percent);
  const figure = t("percent", { percent: window.percent });
  const reset = untilReset(t, window.resets_at, now);
  const pace = weekly ? weeklyPace({ percent: window.percent, resetsAt: window.resets_at, reset: false }, now) : null;
  return (
    <div className="flex min-w-0 flex-col gap-1" data-testid="capacity-window" data-tone={tone}>
      <div className="flex items-baseline justify-between gap-2 text-xs">
        <span id={id} className="text-muted-foreground">{name}</span>
        <span className={cn("font-medium tabular-nums", METER_TEXT[tone])}>{figure}</span>
      </div>
      <Meter value={window.percent} tone={tone} labelledBy={id} valueText={figure} />
      <div className="flex flex-wrap justify-between gap-x-2 text-[11px] text-fg-subtle">
        <span>{reset ? t("resetsIn", { duration: reset }) : window.resets_at ? t("resetsLater") : ""}</span>
        {pace ? <span data-testid="capacity-pace" data-pace={pace.state}>{t(`pace.${pace.state}`, { points: pace.points })}</span> : null}
      </div>
    </div>
  );
}

/**
 * The popover of the Capacity chip: a block for each pool, the low ones first, with its provider's logo, the Session and
 * Weekly meters of the account with the most room (tone by the share, the figure beside it), when each resets, the
 * weekly pace, how many accounts cool down, and the age of the report when it is older than 30 minutes. It ends with a
 * link to the Accounts page.
 */
export function CapacityPopover({ pools, now }: { pools: readonly CapacityPool[]; now: number }) {
  const t = useTranslations("live.capacity");
  const ordered = [...pools].sort((a, b) => Number(exhausted(b)) - Number(exhausted(a)) || peak(b) - peak(a) || a.id.localeCompare(b.id));
  return (
    <PopoverContent align="end" className="w-80 max-w-[calc(100vw-1rem)] gap-3 p-3" data-testid="capacity-popover">
      <h2 className="text-sm font-semibold">{t("title")}</h2>
      <ul className="flex flex-col gap-3">
        {ordered.map((pool) => {
          const age = reportAge(pool, now);
          return (
            <li key={pool.id} className="flex min-w-0 flex-col gap-2 border-t pt-3 first:border-t-0 first:pt-0" data-testid="capacity-pool" data-pool={pool.id}>
              <div className="flex items-center gap-2">
                <Logo provider={pool.provider} />
                <span className="min-w-0 flex-1 truncate text-sm font-medium">{providerName(pool.provider)}</span>
                {pool.cooling > 0 ? <span className="text-xs text-attention">{t("cooling", { count: pool.cooling })}</span> : null}
              </div>
              <Row name={t("session")} window={pool.session} now={now} weekly={false} />
              <Row name={t("weekly")} window={pool.weekly} now={now} weekly />
              {age?.stale ? <span className="text-[11px] text-fg-subtle" data-testid="capacity-age">{age.minutes >= 120 ? t("reportedHours", { hours: Math.floor(age.minutes / 60) }) : t("reportedAgo", { minutes: age.minutes })}</span> : null}
            </li>
          );
        })}
      </ul>
      <Link href="/accounts" className="self-start rounded-xs text-xs font-medium text-primary underline-offset-2 hover:underline" data-testid="capacity-open-accounts">
        {t("open")}
      </Link>
    </PopoverContent>
  );
}
