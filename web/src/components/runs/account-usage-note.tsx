"use client";

import { useTranslations } from "next-intl";

import { usageWindows } from "@/components/data/usage-model";
import { untilReset } from "@/components/live/capacity-text";
import { useNow } from "@/hooks/use-now";

import type { Account } from "./account-model";

export function AccountUsageNote({ account }: { account: Pick<Account, "last_usage"> }) {
  const t = useTranslations("runs.account");
  const tc = useTranslations("live.capacity");
  const clock = useNow(true);
  if (clock === null) return null;
  const now = clock;
  const windows = usageWindows(account.last_usage, now).filter((window) => window.percent !== null);
  const worst = windows.reduce<(typeof windows)[number] | null>((best, one) => (best === null || (one.percent ?? 0) > (best.percent ?? 0) ? one : best), null);
  if (!worst || worst.percent === null) return null;
  const duration = worst.resetsAt && !worst.reset ? untilReset(tc, worst.resetsAt, now) : null;
  const text = duration ? t("usageNote", { percent: worst.percent, duration }) : t("usageNoteNoReset", { percent: worst.percent });
  return (
    <p className="text-xs text-fg-subtle tabular-nums" data-testid="dispatch-account-usage" data-window={worst.name}>
      {text}
    </p>
  );
}
