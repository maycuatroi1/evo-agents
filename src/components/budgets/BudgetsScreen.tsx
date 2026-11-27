"use client";

import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { api } from "@/components/create/api";
import { buttonClass } from "@/components/ui/Button";
import { useT } from "@/components/ui/PrefsProvider";
import type { BudgetLevel, Period } from "@/lib/budgets/model";
import type { AlertView, BudgetView } from "@/lib/budgets/store";
import type { MessageKey } from "@/lib/i18n";
import { BudgetsTab } from "./BudgetsTab";
import { LedgerTab } from "./LedgerTab";

// The Budgets screen over /api/budgets: the Budgets tab shows each budget of the period with what it counted, edits
// its limit, thresholds and rule at the limit, and answers its overrun requests; the Ledger tab lists every connector
// call and hub run of the period with their totals, each exportable as CSV.

export interface BudgetsData {
  period: Period;
  from: string;
  to: string;
  budgets: BudgetView[];
  alerts: AlertView[];
  subjects: Record<Exclude<BudgetLevel, "workspace">, { id: string; name: string }[]>;
}

type Tab = "budgets" | "ledger";
const TABS: { id: Tab; key: MessageKey }[] = [
  { id: "budgets", key: "bud.tab.budgets" },
  { id: "ledger", key: "bud.tab.ledger" },
];

export function BudgetsScreen() {
  const t = useT();
  const [tab, setTab] = useState<Tab>("budgets");
  const [period, setPeriod] = useState<Period>("month");
  const [data, setData] = useState<BudgetsData | null>(null);
  const [error, setError] = useState("");
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const load = useCallback(async () => {
    try {
      setData(await api<BudgetsData>(`/api/budgets?period=${period}`));
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, [period]);
  useEffect(() => {
    void load();
  }, [load]);

  function onTabKey(e: KeyboardEvent<HTMLDivElement>) {
    const at = TABS.findIndex((x) => x.id === tab);
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    const jump = e.key === "Home" ? 0 : e.key === "End" ? TABS.length - 1 : null;
    if (step === undefined && jump === null) return;
    e.preventDefault();
    const next = jump ?? (at + step! + TABS.length) % TABS.length;
    setTab(TABS[next]!.id);
    tabRefs.current[next]?.focus();
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-[1_1_320px]">
          <h1 className="m-0 text-2xl font-semibold">{t("page.budgets")}</h1>
          <p className="mt-1 mb-0 max-w-prose text-ink-2">{t("bud.lead")}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div role="radiogroup" aria-label={t("bud.period")} className="flex rounded-[10px] border border-line-2 p-0.5">
            {(["month", "quarter"] as const).map((p) => (
              <button
                key={p}
                type="button"
                role="radio"
                aria-checked={period === p}
                onClick={() => setPeriod(p)}
                className={`min-h-10 cursor-pointer rounded-lg border-0 px-3 text-sm font-semibold transition-colors duration-150 motion-reduce:transition-none ${
                  period === p ? "bg-signal-soft text-signal-ink" : "bg-transparent text-ink-2 hover:text-ink"
                }`}
              >
                {t(`bud.period.${p}`)}
              </button>
            ))}
          </div>
          <a href={`/api/budgets/ledger?period=${period}&format=csv`} download className={buttonClass("ghost", "md", "min-h-11")}>
            {t("bud.exportCsv")}
          </a>
        </div>
      </div>
      <div role="tablist" aria-label={t("bud.views")} onKeyDown={onTabKey} className="flex overflow-x-auto border-b border-line">
        {TABS.map((x, i) => (
          <button
            key={x.id}
            ref={(el) => {
              tabRefs.current[i] = el;
            }}
            type="button"
            role="tab"
            id={`bud-tab-${x.id}`}
            aria-selected={tab === x.id}
            aria-controls={`bud-panel-${x.id}`}
            tabIndex={tab === x.id ? 0 : -1}
            onClick={() => setTab(x.id)}
            className={`-mb-px min-h-11 shrink-0 cursor-pointer border-0 border-b-2 bg-transparent px-3.5 text-sm font-semibold transition-colors duration-150 motion-reduce:transition-none ${
              tab === x.id ? "border-signal text-ink" : "border-transparent text-ink-2 hover:text-ink"
            }`}
          >
            {t(x.key)}
          </button>
        ))}
      </div>
      {error && (
        <p role="alert" className="m-0 text-sm text-bad">
          {error}
        </p>
      )}
      <div role="tabpanel" id={`bud-panel-${tab}`} aria-labelledby={`bud-tab-${tab}`}>
        {tab === "budgets" && (data ? <BudgetsTab data={data} reload={load} /> : !error && <p className="m-0 text-ink-2">{t("bud.loading")}</p>)}
        {tab === "ledger" && <LedgerTab period={period} />}
      </div>
    </div>
  );
}
