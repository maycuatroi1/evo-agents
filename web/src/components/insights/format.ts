import { useFormatter, useTranslations } from "next-intl";
import { useMemo } from "react";

import { durationParts, utcMidnight } from "./model";

export type InsightFormat = {
  day: (day: string) => string;
  shortDay: (day: string) => string;
  count: (value: number) => string;
  compact: (value: number) => string;
  percent: (rate: number) => string;
  duration: (seconds: number) => string;
  durationTick: (seconds: number) => string;
};

export function useInsightFormat(): InsightFormat {
  const t = useTranslations("insights.format");
  const format = useFormatter();
  return useMemo(
    () => ({
      day: (day) => format.dateTime(utcMidnight(day), { weekday: "short", month: "short", day: "numeric", timeZone: "UTC" }),
      shortDay: (day) => format.dateTime(utcMidnight(day), { month: "short", day: "numeric", timeZone: "UTC" }),
      count: (value) => format.number(value),
      compact: (value) => format.number(value, { notation: "compact", maximumFractionDigits: 1 }),
      percent: (rate) => format.number(rate, { style: "percent", maximumFractionDigits: 0 }),
      duration: (seconds) => {
        if (seconds < 1) return t("under");
        const { hours, minutes, seconds: rest } = durationParts(seconds);
        if (hours > 0) return t("hours", { hours, minutes });
        if (minutes > 0) return t("minutes", { minutes, seconds: rest });
        return t("seconds", { seconds: rest });
      },
      durationTick: (seconds) => {
        if (seconds <= 0) return format.number(0);
        if (seconds % 3600 === 0) return t("tickHours", { hours: seconds / 3600 });
        if (seconds % 60 === 0) return t("tickMinutes", { minutes: seconds / 60 });
        return t("tickSeconds", { seconds });
      },
    }),
    [t, format],
  );
}
