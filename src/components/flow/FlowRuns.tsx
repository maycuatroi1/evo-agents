"use client";

import { Chip, type ChipTone } from "@/components/ui/Chip";
import { usePrefs } from "@/components/ui/PrefsProvider";
import type { MessageKey } from "@/lib/i18n";
import { usd, type FlowRunView } from "./types";

const TONE: Record<string, ChipTone> = { done: "ok", sandbox: "neutral", pending: "signal", running: "signal", blocked: "bad", failed: "bad" };

/** The flow's run history: who ran which revision, what it made again and kept, its estimate and its cost. */
export function FlowRuns({ runs, compact = false }: { runs: FlowRunView[]; compact?: boolean }) {
  const { t, locale } = usePrefs();
  const when = (d: string | Date) => new Date(d).toLocaleString(locale === "vi" ? "vi-VN" : "en-GB", { dateStyle: "short", timeStyle: "short" });
  if (!runs.length) return <p className="m-0 p-4 text-sm text-muted">{t("flow.runs.none")}</p>;
  if (compact)
    return (
      <ul className="m-0 list-none divide-y divide-line p-0">
        {runs.slice(0, 5).map((r) => (
          <li key={r.id} className="flex items-center justify-between gap-2 px-4 py-2 text-xs">
            <span className="min-w-0">
              <span className="block truncate text-ink">{when(r.createdAt)}</span>
              <span className="block text-ink-3">{t("flow.runs.made", { made: r.made, total: Object.keys(r.nodes).length })}</span>
            </span>
            <span className="text-right">
              <Chip tone={TONE[r.status] ?? "neutral"}>{t(`flow.runStatus.${r.status}` as MessageKey)}</Chip>
              <span className="mt-0.5 block font-mono text-ink-2">{usd(r.costUsd)} USD</span>
            </span>
          </li>
        ))}
      </ul>
    );
  const total = runs.reduce((a, r) => a + r.costUsd, 0);
  return (
    <div className="mx-auto w-full max-w-[960px] p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="m-0 text-base font-semibold">{t("flow.runs.title")}</h2>
        <p className="m-0 text-sm text-ink-2">{t("flow.runs.total", { count: runs.length, cost: usd(total) })}</p>
      </div>
      <div className="mt-3 overflow-x-auto rounded-[12px] border border-line">
        <table className="w-full min-w-[560px] border-collapse text-sm">
          <thead className="bg-panel-2 text-left text-xs text-ink-2">
            <tr>
              <th className="px-3 py-2 font-semibold">{t("flow.runs.when")}</th>
              <th className="px-3 py-2 font-semibold">{t("flow.runs.by")}</th>
              <th className="px-3 py-2 font-semibold">{t("flow.runs.status")}</th>
              <th className="px-3 py-2 font-semibold">{t("flow.runs.nodes")}</th>
              <th className="px-3 py-2 text-right font-semibold">{t("flow.runs.estimate")}</th>
              <th className="px-3 py-2 text-right font-semibold">{t("flow.runs.cost")}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {runs.map((r) => (
              <tr key={r.id}>
                <td className="px-3 py-2 whitespace-nowrap">
                  {when(r.createdAt)}
                  <span className="block text-xs text-ink-3">{t("flow.runs.revision", { n: r.revision })}</span>
                </td>
                <td className="px-3 py-2">{r.by}</td>
                <td className="px-3 py-2">
                  <Chip tone={TONE[r.status] ?? "neutral"}>{t(`flow.runStatus.${r.status}` as MessageKey)}</Chip>
                </td>
                <td className="px-3 py-2 text-ink-2">{t("flow.runs.made", { made: r.made, total: Object.keys(r.nodes).length })}</td>
                <td className="px-3 py-2 text-right font-mono text-ink-2">{usd(r.estimateUsd)}</td>
                <td className="px-3 py-2 text-right font-mono">{usd(r.costUsd)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
