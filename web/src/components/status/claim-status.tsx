"use client";

import { Archive, CircleCheck, CircleDashed, CircleX, FlaskConical } from "lucide-react";
import { useTranslations } from "next-intl";

import type { components } from "@/lib/api/schema";

import { OtherStatusBadge, type StatusLook, StatusPill, type StatusPillProps } from "./status-badge";

export type ClaimStatus = components["schemas"]["CanvasClaim"]["status"];

export const CLAIM_STATUS_LOOKS = {
  assumption: { tone: "neutral", icon: CircleDashed },
  testing: { tone: "review", icon: FlaskConical },
  validated: { tone: "success", icon: CircleCheck },
  invalidated: { tone: "danger", icon: CircleX },
  retired: { tone: "outline", icon: Archive },
} as const satisfies Record<ClaimStatus, StatusLook>;

export function isClaimStatus(value: string): value is ClaimStatus {
  return Object.hasOwn(CLAIM_STATUS_LOOKS, value);
}

export function ClaimStatusBadge({ status, ...props }: StatusPillProps & { status: ClaimStatus }) {
  const t = useTranslations("canvas.status");
  return <StatusPill look={CLAIM_STATUS_LOOKS[status]} label={t(status)} data-status={status} data-testid="claim-status" {...props} />;
}

export function AnyClaimStatusBadge({ status, ...props }: StatusPillProps & { status: string }) {
  return isClaimStatus(status) ? <ClaimStatusBadge status={status} {...props} /> : <OtherStatusBadge raw={status} data-testid="claim-status" {...props} />;
}
