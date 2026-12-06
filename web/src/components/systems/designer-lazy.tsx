"use client";

import { RotateCw, TriangleAlert } from "lucide-react";
import dynamic from "next/dynamic";
import { useTranslations } from "next-intl";

import { StatePanel } from "@/components/states/states";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import type { SystemOut } from "@/lib/systems";
import { cn } from "@/lib/utils";

import { DESIGNER_FRAME, type DesignerProps } from "./designer-frame";

function DesignerSkeleton() {
  return <Skeleton className={cn(DESIGNER_FRAME, "rounded-md")} aria-busy="true" data-testid="system-designer-loading" />;
}

function DesignerLoadError() {
  const t = useTranslations("systems.designer");
  return (
    <StatePanel icon={TriangleAlert} tone="danger" title={t("loadFailed")} description={t("loadFailedHint")} className={cn(DESIGNER_FRAME, "justify-center shadow-none")} testId="system-designer-error">
      <Button type="button" variant="outline" onClick={() => window.location.reload()}>
        <RotateCw aria-hidden="true" />
        {t("reload")}
      </Button>
    </StatePanel>
  );
}

export const SystemDesigner = dynamic<DesignerProps>(
  () => import("./designer").then((module) => module.default).catch(() => DesignerLoadError),
  { ssr: false, loading: DesignerSkeleton },
);

export const SystemObserver = dynamic<{ project: string; system: SystemOut }>(
  () => import("./observer").then((module) => module.default).catch(() => DesignerLoadError),
  { ssr: false, loading: DesignerSkeleton },
);

export const SystemOpsPanel = dynamic<{ project: string; system: SystemOut }>(
  () => import("./ops-panel").then((module) => module.OpsPanel).catch(() => DesignerLoadError),
  { ssr: false, loading: () => <Skeleton className="h-64 w-full rounded-lg" aria-busy="true" data-testid="ops-panel-loading" /> },
);
