"use client";

import dynamic from "next/dynamic";

import { Skeleton } from "@/components/ui/skeleton";

import type { StepReportMessageProps } from "./trace-report";

function ReportSkeleton() {
  return <Skeleton className="h-24 w-full rounded-md" aria-busy="true" data-testid="trace-report-loading" />;
}

function ReportLoadError({ text, message }: StepReportMessageProps) {
  return message(text);
}

export const StepReportMessage = dynamic<StepReportMessageProps>(
  () => import("./trace-report").then((module) => module.StepReportMessage).catch(() => ReportLoadError),
  { loading: ReportSkeleton },
);
