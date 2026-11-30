"use client";

import { useQuery } from "@tanstack/react-query";
import { Gauge } from "lucide-react";
import { useTranslations } from "next-intl";

import { Popover, PopoverTrigger } from "@/components/ui/popover";
import { useNow } from "@/hooks/use-now";
import { browserApi } from "@/lib/api/browser";
import { cn } from "@/lib/utils";

import { capacityQuery, exhausted, hottest, lowPools, peak, providerName, toneOf } from "./capacity-model";
import { CapacityPopover } from "./capacity-popover";
import { untilReset } from "./capacity-text";

const TONE_TEXT = { normal: "text-foreground", warning: "text-attention", danger: "text-danger" } as const;

/**
 * The Capacity chip, in the top bar and at the foot of Home's rail: it shows only when a pool of the visitor's model
 * accounts runs low (a window at 80% or more, or no account to take), naming the most urgent provider with its share
 * and when it resets ("Claude 92%, resets in 1 h 12 min"); the other pools fold into "+N". It opens the Capacity
 * popover. Under 768 px it is an icon with an attention dot, the whole label kept for a screen reader. It reads what the
 * hub stored (GET /v1/me/capacity), a minute apart, and renders nothing before the first answer.
 */
export function CapacityChip() {
  const t = useTranslations("live.capacity");
  const { data } = useQuery(capacityQuery(browserApi));
  const clock = useNow(true);
  const low = lowPools(data?.pools ?? []);
  const first = low[0];
  if (!first || clock === null) return null;
  const now = clock;
  const worst = hottest(first);
  const provider = providerName(first.provider);
  const percent = peak(first);
  const gone = exhausted(first);
  const reset = untilReset(t, worst?.window.resets_at ?? null, now);
  const more = low.length - 1;
  const shown = gone ? t("chip.cooling", { provider }) : t("chip.share", { provider, percent });
  const label = [
    gone ? t("label.cooling", { provider }) : t("label.share", { provider, percent }),
    reset ? t("label.reset", { duration: reset }) : null,
    more > 0 ? t("label.more", { count: more }) : null,
  ]
    .filter(Boolean)
    .join(". ");
  const tone = toneOf(gone ? 100 : percent);
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={label}
          title={label}
          className="relative inline-flex h-8 min-w-8 shrink-0 cursor-pointer items-center justify-center gap-1.5 rounded-sm px-2 text-xs text-muted-foreground transition-colors duration-fast ease-standard hover:bg-accent hover:text-foreground aria-expanded:bg-accent max-md:h-11 max-md:min-w-11"
          data-testid="capacity-chip"
          data-tone={tone}
          data-pools={low.length}
        >
          <Gauge className="size-4 shrink-0 max-md:size-5" aria-hidden="true" />
          <span className="inline-flex items-baseline gap-1 whitespace-nowrap max-md:hidden" aria-hidden="true">
            <span className={cn("font-medium tabular-nums", TONE_TEXT[tone])}>{shown}</span>
            {reset ? <span className="text-fg-subtle">{t("chip.reset", { duration: reset })}</span> : null}
            {more > 0 ? <span className="rounded-full bg-muted px-1.5 text-[11px] font-medium tabular-nums">+{more}</span> : null}
          </span>
          <span
            className={cn("absolute top-1.5 right-1.5 hidden size-2 rounded-full max-md:block", tone === "danger" ? "bg-danger-solid" : "bg-attention-solid")}
            aria-hidden="true"
            data-testid="capacity-chip-dot"
          />
        </button>
      </PopoverTrigger>
      <CapacityPopover pools={data?.pools ?? []} now={now} />
    </Popover>
  );
}
