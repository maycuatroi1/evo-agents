"use client";

import { type useTranslations } from "next-intl";

import { resetWhen } from "@/components/data/usage-model";

type T = ReturnType<typeof useTranslations<"live.capacity">>;

/** "2 h 48 min" from a window's reset at `now`; null when the reset has passed or is more than a day away. */
export function untilReset(t: T, resetsAt: string | null, now: number): string | null {
  if (!resetsAt) return null;
  const when = resetWhen(resetsAt, now);
  if (when.kind !== "in") return null;
  const { hours, minutes } = when;
  return hours && minutes ? t("duration.hoursMinutes", { hours, minutes }) : hours ? t("duration.hours", { hours }) : t("duration.minutes", { minutes });
}
