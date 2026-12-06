"use client";

import { CircleCheck, Clock, Lock } from "lucide-react";
import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { OutputStrip } from "@/components/data/output-strip";
import { useStatusText } from "@/components/status/status-badge";

import { isHubDecision } from "./model";
import type { Decision } from "./queries";

export function DecisionFiles({ decision }: { decision: Decision }) {
  const t = useTranslations("outputs.strip");
  return <OutputStrip outputs={decision.outputs ?? []} label={t("question")} testId="decision-files" />;
}

export function NoFormNote({ decision, access }: { decision: Decision; access: "notOwner" | "runGone" }) {
  const t = useTranslations("inbox.decision");
  const tState = useStatusText("run");
  return (
    <p className="flex items-start gap-2 rounded-sm bg-surface-sunken px-3 py-2.5 text-[13px] leading-[18px] text-pretty text-muted-foreground" data-testid="decision-locked" data-reason={access}>
      <Lock className="mt-px size-4 shrink-0" aria-hidden="true" />
      <span>
        {access === "notOwner"
          ? t("onlyOwner", { owner: decision.asked_of, run: decision.run_id })
          : t("runGone", { run: decision.run_id, state: tState(decision.run_state) })}
      </span>
    </p>
  );
}

export function ClosedNote({ decision }: { decision: Decision }) {
  const t = useTranslations("inbox.decision");
  if (decision.state !== "expired" && decision.state !== "cancelled") return null;
  return (
    <p className="flex items-start gap-2 text-[13px] leading-[18px] text-pretty text-muted-foreground" data-testid="decision-closed">
      <Lock className="mt-px size-4 shrink-0" aria-hidden="true" />
      <span>{decision.state === "expired" ? t("expired", { run: decision.run_id }) : t("cancelled", { run: decision.run_id })}</span>
    </p>
  );
}

export function DeliveryNote({ decision, when }: { decision: Decision; when: ReactNode }) {
  const t = useTranslations("inbox.decision");
  const hub = isHubDecision(decision);
  const Icon = hub || decision.delivered_at ? CircleCheck : Clock;
  return (
    <p className="flex items-start gap-1.5 text-xs text-muted-foreground" data-testid="decision-delivery" data-delivered={decision.delivered_at ? "true" : "false"}>
      <Icon className="mt-px size-3.5 shrink-0" aria-hidden="true" />
      {hub ? (
        <span>{t("hubTook")}</span>
      ) : decision.delivered_at ? (
        <span>
          {t("delivered")} {when}
        </span>
      ) : (
        <span>{t("notDelivered")}</span>
      )}
    </p>
  );
}
