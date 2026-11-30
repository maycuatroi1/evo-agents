"use client";

import { useTranslations } from "next-intl";

import { notify } from "@/components/feedback/toast";
import { useShowCount } from "@/components/shell/use-attention-badge";
import { writeShowCount } from "@/lib/attention-badge";

import { SettingsCard } from "./parts";
import { SwitchRow } from "./privacy-card";

/**
 * Whether this browser shows the number of decisions that need the member in its tab (title, favicon dot, app badge). It
 * is a choice of this browser, kept in its storage, and applies as soon as it is flipped; on until turned off.
 */
export function TabCountCard({ className }: { className?: string }) {
  const t = useTranslations("notifications.tabCount");
  const on = useShowCount();
  return (
    <SettingsCard title={t("title")} testId="tab-count-card" className={className}>
      <SwitchRow
        label={t("label")}
        hint={t("hint")}
        checked={on}
        busy={false}
        onChange={(next) => {
          writeShowCount(next);
          void notify({ tone: "success", text: next ? t("on") : t("off") });
        }}
        testId="tab-count"
      />
    </SettingsCard>
  );
}
