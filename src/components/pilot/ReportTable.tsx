"use client";

import { Chip, type ChipTone } from "@/components/ui/Chip";
import { usePrefs } from "@/components/ui/PrefsProvider";
import type { PilotFigure, PilotReport, PilotStatus } from "@/lib/pilot/metrics";

const TONE: Record<PilotStatus, ChipTone> = { met: "ok", missed: "bad", no_data: "neutral", no_target: "neutral" };

export function useFigure() {
  const { t, locale } = usePrefs();
  const n = (v: number) => v.toLocaleString(locale === "vi" ? "vi-VN" : "en-US", { maximumFractionDigits: 2 });
  const show = (v: number | null, unit: PilotFigure["unit"]) => (v === null ? "-" : unit === "ratio" ? `${n(Math.round(v * 1000) / 10)}%` : unit === "hours" ? `${n(v)} h` : n(v));
  return { t, n, show };
}

/** The measures of a pilot report: each with its baseline, what was measured, its target and whether it is met. */
export function ReportTable({ report }: { report: PilotReport }) {
  const { t, show } = useFigure();
  return (
    <table className="w-full text-sm">
      <thead className="text-left text-ink-3">
        <tr>
          <th className="py-2 pr-3">{t("pilot.col.measure")}</th>
          <th className="py-2 pr-3">{t("pilot.col.baseline")}</th>
          <th className="py-2 pr-3">{t("pilot.col.value")}</th>
          <th className="py-2 pr-3">{t("pilot.col.target")}</th>
          <th className="py-2">{t("pilot.col.status")}</th>
        </tr>
      </thead>
      <tbody>
        {report.figures.map((f) => (
          <tr key={f.key} className="border-t border-line align-top">
            <td className="py-2 pr-3 font-medium">{t(`pilot.m.${f.key}` as const)}</td>
            <td className="py-2 pr-3">{show(f.baseline, f.unit)}</td>
            <td className="py-2 pr-3 font-semibold">{show(f.value, f.unit)}</td>
            <td className="py-2 pr-3">{f.target === null ? "-" : t(`pilot.better.${f.better}` as const, { n: show(f.target, f.unit) })}</td>
            <td className="py-2">
              <Chip tone={TONE[f.status]} dot>
                {t(`pilot.status.${f.status}` as const)}
              </Chip>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** The lines above the table: which spaces and dates, how much was measured, how many measures are met, the AI spend. */
export function ReportLead({ report }: { report: PilotReport }) {
  const { t, n } = useFigure();
  const day = (iso: string) => iso.slice(0, 10);
  return (
    <div className="space-y-1 text-sm text-ink-2">
      <p className="m-0">
        {report.spaces.join(", ")}: {day(report.from)} - {day(report.to)}
      </p>
      <p className="m-0">{t("pilot.scope", { campaigns: report.campaigns, deliverables: report.approvedDeliverables })}</p>
      <p className="m-0 font-semibold text-ink">{t("pilot.summary", { met: report.met, measured: report.measured })}</p>
      <p className="m-0">{t("pilot.cost", { spent: n(report.aiCostUsd), ceiling: report.ceilingUsd === null ? t("pilot.noCeiling") : `${n(report.ceilingUsd)} USD` })}</p>
    </div>
  );
}
