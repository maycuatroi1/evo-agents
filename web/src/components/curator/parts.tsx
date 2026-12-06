import { useTranslations } from "next-intl";

import type { ShiftHours } from "./shift-hours";

export const TEXT_LINK = "rounded-xs text-brand underline decoration-brand/40 underline-offset-4 hover:decoration-current";

export { Fact, Facts, useDay, useMoney } from "@/components/data/facts";

export function useShiftText(): { hours: (hours: ShiftHours) => string; empty: (hours: ShiftHours) => string } {
  const t = useTranslations("curator.schedule");
  const tNights = useTranslations("curator.nights");
  const tPeriod = useTranslations("curator.periods");
  return {
    hours: (hours) =>
      hours.kind === "window"
        ? t("windowValue", { start: hours.start, end: hours.end, timezone: hours.timezone })
        : hours.quiet
          ? t("pacedValue", { period: tPeriod(hours.period), start: hours.quiet.start, end: hours.quiet.end, timezone: hours.timezone })
          : t("pacedAlways", { period: tPeriod(hours.period), timezone: hours.timezone }),
    empty: (hours) =>
      hours.kind === "window"
        ? tNights("empty", { start: hours.start, timezone: hours.timezone })
        : tNights("emptyPaced", { period: tPeriod(hours.period), timezone: hours.timezone }),
  };
}
