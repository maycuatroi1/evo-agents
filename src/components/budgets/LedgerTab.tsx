"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/components/create/api";
import { label, when } from "@/components/access/shared";
import { buttonClass } from "@/components/ui/Button";
import { Chip, ToggleChip } from "@/components/ui/Chip";
import { usePrefs } from "@/components/ui/PrefsProvider";
import { GROUPS, type LedgerGroup, type LedgerKind, type LedgerRow, type LedgerTotal, type Period } from "@/lib/budgets/model";
import { money } from "./shared";

const COLS = "md:grid-cols-[130px_120px_minmax(0,2fr)_minmax(0,1fr)_minmax(0,1fr)_110px]";

export function LedgerTab({ period }: { period: Period }) {
  const { t, locale } = usePrefs();
  const [kind, setKind] = useState<LedgerKind | "all">("all");
  const [group, setGroup] = useState<LedgerGroup>("connector");
  const [data, setData] = useState<{ rows: LedgerRow[]; totals: Record<LedgerGroup, LedgerTotal[]> } | null>(null);
  const [error, setError] = useState("");
  const query = new URLSearchParams({ period, ...(kind !== "all" ? { kind } : {}) }).toString();

  const load = useCallback(async () => {
    try {
      setData(await api(`/api/budgets/ledger?${query}`));
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, [query]);
  useEffect(() => {
    void load();
  }, [load]);

  // The totals count every row of the period; the list holds the newest of them.
  const total = (data?.totals.connector ?? []).reduce((n, x) => n + x.costUsd, 0);
  const rowsInPeriod = (data?.totals.connector ?? []).reduce((n, x) => n + x.calls + x.runs, 0);

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <div role="group" aria-label={t("bud.led.filters")} className="flex flex-wrap gap-2">
          {(["all", "call", "run"] as const).map((k) => (
            <ToggleChip key={k} pressed={kind === k} onClick={() => setKind(k)} className="min-h-11 font-semibold">
              {t(`bud.led.${k}`)}
            </ToggleChip>
          ))}
        </div>
        <span className="hidden flex-1 sm:block" />
        <Chip mono>
          {t("bud.total")} {money(total, locale, 2)}
        </Chip>
        <a href={`/api/budgets/ledger?${query}&format=csv`} download className={buttonClass("ghost", "md", "min-h-11")}>
          {t("bud.exportCsv")}
        </a>
      </div>
      {error && (
        <p role="alert" className="m-0 text-sm text-bad">
          {error}
        </p>
      )}
      <div className="overflow-hidden rounded-[14px] border border-line bg-panel">
        <div aria-hidden className={`hidden gap-3 border-b border-line px-4 py-2.5 md:grid ${COLS}`}>
          {(["time", "kind", "what", "campaign", "person", "cost"] as const).map((c) => (
            <span key={c} className={`${label} ${c === "cost" ? "text-right" : ""}`}>
              {t(`bud.col.${c}`)}
            </span>
          ))}
        </div>
        <ul aria-label={t("bud.tab.ledger")} className="m-0 list-none p-0">
          {(data?.rows ?? []).map((r) => (
            <li key={`${r.kind}:${r.id}`} className={`grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-0.5 border-b border-line px-4 py-2.5 last:border-b-0 ${COLS}`}>
              <span className="hidden font-mono text-[11.5px] text-ink-3 md:block">{when(r.at)}</span>
              <span className="hidden md:block">
                <Chip tone={r.kind === "run" ? "signal" : "neutral"}>{t(`bud.kind.${r.kind}`)}</Chip>
              </span>
              <span className="min-w-0 text-[13px]">
                <span className="block font-semibold text-ink [overflow-wrap:anywhere]">{r.what}</span>
                <span className="block text-xs text-ink-3 [overflow-wrap:anywhere]">
                  {r.detail}
                  <span className="md:hidden">
                    {r.detail ? ", " : ""}
                    {when(r.at)}
                  </span>
                </span>
              </span>
              <span className="hidden truncate text-[13px] text-ink-2 md:block">{r.campaign ?? "-"}</span>
              <span className="hidden truncate text-[13px] text-ink-2 md:block">{r.person ?? r.login ?? t("bud.system")}</span>
              <span className="text-right font-mono text-[13px] font-semibold text-ink">{money(r.costUsd, locale, 2)}</span>
            </li>
          ))}
        </ul>
        {data && data.rows.length === 0 && <p className="m-0 px-4 py-3 text-sm text-ink-2">{t("bud.ledNone")}</p>}
      </div>
      {data && data.rows.length < rowsInPeriod && (
        <p className="m-0 text-xs text-ink-2">{t("bud.ledCapped", { n: String(data.rows.length), total: String(rowsInPeriod) })}</p>
      )}
      <p className="m-0 text-xs text-ink-3">{t("bud.ledNote")}</p>

      <section aria-labelledby="bud-totals" className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <h2 id="bud-totals" className="m-0 text-[15px] font-semibold">
            {t("bud.totals")}
          </h2>
          <div role="group" aria-label={t("bud.totals")} className="flex flex-wrap gap-2">
            {GROUPS.map((g) => (
              <ToggleChip key={g} pressed={group === g} onClick={() => setGroup(g)} className="min-h-11 font-semibold">
                {t(`bud.group.${g}`)}
              </ToggleChip>
            ))}
          </div>
          <span className="hidden flex-1 sm:block" />
          <a href={`/api/budgets/ledger?${query}&group=${group}&format=csv`} download className={buttonClass("ghost", "md", "min-h-11")}>
            {t("bud.exportCsv")}
          </a>
        </div>
        <div className="overflow-hidden rounded-[14px] border border-line bg-panel">
          <div aria-hidden className="grid grid-cols-[minmax(0,1fr)_60px_60px_110px] gap-3 border-b border-line px-4 py-2.5">
            <span className={label}>{t(`bud.group.${group}`)}</span>
            <span className={`${label} text-right`}>{t("bud.col.calls")}</span>
            <span className={`${label} text-right`}>{t("bud.col.runs")}</span>
            <span className={`${label} text-right`}>{t("bud.col.cost")}</span>
          </div>
          <ul aria-label={`${t("bud.totals")} ${t(`bud.group.${group}`)}`} className="m-0 list-none p-0">
            {(data?.totals[group] ?? []).map((x) => (
              <li key={x.key} className="grid grid-cols-[minmax(0,1fr)_60px_60px_110px] items-center gap-3 border-b border-line px-4 py-2.5 text-[13px] last:border-b-0">
                <span className="truncate font-semibold text-ink">{x.label}</span>
                <span className="text-right font-mono text-ink-2">{x.calls}</span>
                <span className="text-right font-mono text-ink-2">{x.runs}</span>
                <span className="text-right font-mono font-semibold text-ink">{money(x.costUsd, locale, 2)}</span>
              </li>
            ))}
          </ul>
          {data && data.totals[group].length === 0 && <p className="m-0 px-4 py-3 text-sm text-ink-2">{t("bud.ledNone")}</p>}
        </div>
      </section>
    </div>
  );
}
