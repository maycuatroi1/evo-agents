"use client";

import { useEffect, useMemo, useState } from "react";
import { api } from "@/components/create/api";
import { label, when } from "@/components/access/shared";
import { Button } from "@/components/ui/Button";
import { Chip, ToggleChip } from "@/components/ui/Chip";
import { usePrefs } from "@/components/ui/PrefsProvider";
import { DEFAULT_THRESHOLDS, LEVELS, type AtLimit, type BudgetLevel } from "@/lib/budgets/model";
import type { BudgetView } from "@/lib/budgets/store";
import type { BudgetsData } from "./BudgetsScreen";
import { BAR, SCALE, input as field, money, toneOf } from "./shared";

const keyOf = (b: { level: BudgetLevel; subject: string }) => `${b.level}:${b.subject}`;

/** A bar of spent against the limit, with ticks at the thresholds. */
function Bar({ percent, ticks, tall = false }: { percent: number; ticks: number[]; tall?: boolean }) {
  return (
    <span aria-hidden className={`relative block overflow-hidden rounded-[4px] border border-line bg-panel-2 ${tall ? "h-2.5" : "h-2"}`}>
      <i className={`absolute inset-y-0 left-0 rounded-[3px] ${BAR[toneOf(percent)]}`} style={{ width: `${(Math.min(percent, SCALE) / SCALE) * 100}%` }} />
      {ticks.map((x) => (
        <i key={x} className="absolute -inset-y-px w-px bg-line-2" style={{ left: `${(x / SCALE) * 100}%` }} />
      ))}
    </span>
  );
}

export function BudgetsTab({ data, reload }: { data: BudgetsData; reload: () => Promise<void> }) {
  const { t, locale } = usePrefs();
  const usd = (n: number) => money(n, locale);
  const [level, setLevel] = useState<BudgetLevel>("campaign");
  const rows = data.budgets.filter((b) => b.level === level);
  const [sel, setSel] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const selected = data.budgets.find((b) => keyOf(b) === sel && b.level === level) ?? null;
  useEffect(() => {
    // The first budget of the level opens on its own; a new one waits for its subject.
    if (!adding && !selected && rows[0]) setSel(keyOf(rows[0]));
  }, [adding, selected, rows]);

  const ws = data.budgets.find((b) => b.level === "workspace");
  const periodLabel = new Date(data.from).toLocaleDateString(locale === "vi" ? "vi-VN" : "en-US", { month: "long", year: "numeric", timeZone: "UTC" });
  const periodName = data.period === "quarter" ? `Q${Math.floor(new Date(data.from).getUTCMonth() / 3) + 1} ${new Date(data.from).getUTCFullYear()}` : periodLabel;

  return (
    <div className="flex flex-col gap-4">
      <section className="rounded-[14px] border border-line bg-panel p-4" aria-label={t("bud.wsLine", { period: periodName })}>
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h2 className="m-0 text-[15px] font-semibold">{t("bud.wsLine", { period: periodName })}</h2>
          {ws && (
            <span className="font-mono text-sm text-ink-2">
              {usd(ws.spentUsd)} {t("bud.of", { limit: usd(ws.limitUsd + ws.grantedUsd) })}
            </span>
          )}
          {ws && <Chip tone={toneOf(ws.percent)}>{ws.percent}%</Chip>}
        </div>
        {ws ? (
          <div className="mt-3 flex flex-col gap-1.5">
            <Bar percent={ws.percent} ticks={ws.thresholds} tall />
            <p className="m-0 text-xs text-ink-3">{t("bud.ticks")}</p>
          </div>
        ) : (
          <p className="mt-2 mb-0 text-sm text-ink-2">{t("bud.wsNone")}</p>
        )}
      </section>

      <div role="group" aria-label={t("bud.scopes")} className="flex flex-wrap gap-2">
        {LEVELS.map((l) => (
          <ToggleChip
            key={l}
            pressed={level === l}
            onClick={() => {
              setLevel(l);
              setSel(null);
              setAdding(false);
            }}
            className="min-h-11 font-semibold"
          >
            {t(`bud.level.${l}`)}
          </ToggleChip>
        ))}
      </div>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1.6fr)_minmax(320px,1fr)]">
        <div className="min-w-0 overflow-hidden rounded-[14px] border border-line bg-panel">
          <div aria-hidden className="hidden grid-cols-[minmax(0,1.4fr)_minmax(0,1.4fr)_70px_minmax(0,1fr)] gap-3 border-b border-line px-4 py-2.5 md:grid">
            <span className={label}>{t(`bud.level.${level}`)}</span>
            <span className={label}>{t("bud.col.spent")}</span>
            <span className={label}>{t("bud.col.pct")}</span>
            <span className={label}>{t("bud.col.atLimit")}</span>
          </div>
          <ul aria-label={t(`bud.level.${level}`)} className="m-0 list-none p-0">
            {rows.map((b) => {
              const on = !adding && keyOf(b) === sel;
              return (
                <li key={keyOf(b)} className="border-b border-line last:border-b-0">
                  <button
                    type="button"
                    aria-pressed={on}
                    onClick={() => {
                      setSel(keyOf(b));
                      setAdding(false);
                    }}
                    className={`grid min-h-11 w-full cursor-pointer grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1.5 border-0 px-4 py-3 text-left transition-colors duration-150 motion-reduce:transition-none md:grid-cols-[minmax(0,1.4fr)_minmax(0,1.4fr)_70px_minmax(0,1fr)] ${
                      on ? "bg-signal-soft" : "bg-transparent hover:bg-hover"
                    }`}
                  >
                    <span className="min-w-0">
                      <span className="block truncate text-[13.5px] font-semibold text-ink">{b.name}</span>
                      {b.source !== "budget" && <span className="block text-[11.5px] text-ink-3">{t(`bud.source.${b.source}`)}</span>}
                    </span>
                    <span className="font-mono text-[13px] font-semibold text-ink md:hidden">{b.percent}%</span>
                    <span className="col-span-2 flex min-w-0 flex-col gap-1 md:col-span-1">
                      <span className="font-mono text-xs text-ink-2">
                        {usd(b.spentUsd)} {t("bud.of", { limit: usd(b.limitUsd + b.grantedUsd) })}
                      </span>
                      <Bar percent={b.percent} ticks={b.thresholds} />
                    </span>
                    <span className="hidden font-mono text-[13px] font-semibold text-ink md:block">{b.percent}%</span>
                    <span className="col-span-2 md:col-span-1">
                      <Chip tone={b.atLimit === "block" ? "bad" : "warn"}>{t(`bud.policy.${b.atLimit}`)}</Chip>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
          {rows.length === 0 && <p className="m-0 px-4 py-3 text-sm text-ink-2">{t("bud.none")}</p>}
          {!(level === "workspace" && rows.length > 0) && (
            <div className="border-t border-line px-4 py-3">
              <Button
                className="min-h-11"
                aria-expanded={adding}
                onClick={() => {
                  setAdding(true);
                  setSel(null);
                }}
              >
                {t("bud.add")}
              </Button>
            </div>
          )}
        </div>

        {(adding || selected) && (
          <Editor
            key={adding ? `new:${level}` : keyOf(selected!)}
            level={level}
            budget={adding ? null : selected}
            data={data}
            done={async (gone) => {
              await reload();
              if (gone) setSel(null);
              setAdding(false);
            }}
          />
        )}
      </div>

      <Alerts data={data} />
    </div>
  );
}

function Editor({ level, budget, data, done }: { level: BudgetLevel; budget: BudgetView | null; data: BudgetsData; done: (gone: boolean) => Promise<void> }) {
  const { t, locale } = usePrefs();
  const usd = (n: number) => money(n, locale);
  const [subject, setSubject] = useState(budget?.subject ?? "");
  const [limit, setLimit] = useState(budget ? String(budget.limitUsd) : "");
  const [thresholds, setThresholds] = useState((budget?.thresholds ?? DEFAULT_THRESHOLDS).join(", "));
  const [atLimit, setAtLimit] = useState<AtLimit>(budget?.atLimit ?? "block");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const taken = useMemo(() => new Set(data.budgets.filter((b) => b.level === level).map((b) => b.subject)), [data.budgets, level]);
  const options = level === "workspace" ? [] : data.subjects[level].filter((s) => !taken.has(s.id));
  const parsed = thresholds
    .split(/[,\s]+/)
    .filter(Boolean)
    .map(Number);
  const ticks = [...new Set([...parsed.filter((n) => Number.isInteger(n) && n >= 1 && n <= 100), 100])].sort((a, b) => a - b);
  const percent = budget?.percent ?? 0;
  const id = (s: string) => `bud-${s}`;

  async function save() {
    setBusy(true);
    setError("");
    try {
      await api("/api/budgets", {
        method: "PUT",
        body: { level, subject: level === "workspace" ? "" : subject, period: data.period, limitUsd: Number(limit), thresholds: parsed, atLimit },
      });
      setNote(t("bud.saved"));
      await done(false);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function remove() {
    if (!budget) return;
    setBusy(true);
    try {
      await api("/api/budgets", { method: "DELETE", body: { level, subject: budget.subject, period: data.period } });
      await done(true);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function decide(reqId: string, approve: boolean) {
    setBusy(true);
    setError("");
    try {
      await api(`/api/budgets/overruns/${reqId}`, { method: "POST", body: { approve } });
      await done(false);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const thText = (x: number) => (x >= 100 ? t(atLimit === "block" ? "bud.th.block" : "bud.th.ask") : x >= 80 ? t("bud.th.mid") : t("bud.th.low"));

  return (
    <aside aria-label={budget?.name ?? t("bud.add")} className="flex min-w-0 flex-col gap-4 rounded-[14px] border border-line bg-panel p-4">
      <div>
        <p className={label}>{t(`bud.level.${level}`)}</p>
        {budget ? (
          <>
            <h2 className="mt-1 mb-0 text-lg font-semibold [overflow-wrap:anywhere]">{budget.name}</h2>
            <p className="mt-1 mb-0 font-mono text-xs text-ink-2">
              {usd(budget.spentUsd)} {t("bud.of", { limit: usd(budget.limitUsd + budget.grantedUsd) })}, {budget.percent}%
            </p>
            {budget.grantedUsd > 0 && <p className="mt-1 mb-0 text-xs text-ink-3">{t("bud.granted", { amount: usd(budget.grantedUsd) })}</p>}
          </>
        ) : (
          <h2 className="mt-1 mb-0 text-lg font-semibold">{t("bud.add")}</h2>
        )}
      </div>

      {!budget && level !== "workspace" && (
        <label className="flex flex-col gap-1.5" htmlFor={id("subject")}>
          <span className={label}>{t("bud.subject")}</span>
          <select id={id("subject")} value={subject} onChange={(e) => setSubject(e.target.value)} className={field}>
            <option value="">{t("bud.pickSubject")}</option>
            {options.map((o) => (
              <option key={o.id} value={o.id}>
                {o.name}
              </option>
            ))}
          </select>
        </label>
      )}

      <label className="flex flex-col gap-1.5" htmlFor={id("limit")}>
        <span className={label}>{t("bud.limit")}</span>
        <span className="flex items-center gap-2">
          <input
            id={id("limit")}
            type="number"
            inputMode="decimal"
            min={0}
            step={1}
            value={limit}
            onChange={(e) => setLimit(e.target.value)}
            className={`${field} w-36 font-mono`}
          />
          <span className="text-sm text-ink-2">{t(`bud.perPeriod.${data.period}`)}</span>
        </span>
      </label>
      {budget && budget.source !== "budget" && <p className="-mt-2 mb-0 text-xs text-ink-3">{t("bud.capNote")}</p>}

      <div className="flex flex-col gap-2">
        <span className={label}>{t("bud.thresholds")}</span>
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {ticks.map((x) => (
            <li key={x} className="grid grid-cols-[44px_minmax(0,1fr)_auto] items-start gap-2 text-[13px]">
              <span className="font-mono font-semibold text-ink">{x}%</span>
              <span className="text-ink-2">{thText(x)}</span>
              {budget && <Chip tone={percent >= x ? toneOf(x) : "neutral"}>{t(percent >= x ? "bud.th.reached" : "bud.th.ahead")}</Chip>}
            </li>
          ))}
        </ul>
        <label className="flex flex-col gap-1.5" htmlFor={id("thresholds")}>
          <span className="text-xs text-ink-3">{t("bud.thresholdsEdit")}</span>
          <input id={id("thresholds")} value={thresholds} onChange={(e) => setThresholds(e.target.value)} className={`${field} font-mono`} maxLength={40} />
        </label>
      </div>

      <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
        <legend className={`${label} mb-2`}>{t("bud.atHundred")}</legend>
        {(["block", "ask"] as const).map((a) => (
          <label key={a} className="flex min-h-11 cursor-pointer items-center gap-2.5 rounded-[10px] border border-line-2 px-3 text-sm">
            <input type="radio" name={id("at")} checked={atLimit === a} onChange={() => setAtLimit(a)} className="h-4 w-4 accent-[var(--signal)]" />
            {t(`bud.at.${a}`)}
          </label>
        ))}
        <p className="m-0 text-xs text-ink-3">{t("bud.policyNote")}</p>
      </fieldset>

      {budget && (
        <div className="flex flex-col gap-2">
          <span className={label}>{t("bud.requests")}</span>
          {budget.requests.length === 0 && <p className="m-0 text-sm text-ink-2">{t("bud.noReqs")}</p>}
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {budget.requests.map((q) => (
              <li key={q.id} className="flex flex-col gap-2 rounded-[10px] border border-line-2 p-3 text-[13px]">
                <span className="text-ink [overflow-wrap:anywhere]">{t("bud.request", { who: q.requester === "system" ? t("bud.system") : q.requester, amount: usd(q.amountUsd), reason: q.reason })}</span>
                <span className="font-mono text-[11.5px] text-ink-3">{when(q.createdAt)}</span>
                {q.status === "open" ? (
                  <span className="flex flex-wrap gap-2">
                    <Button className="min-h-11" disabled={busy} onClick={() => void decide(q.id, false)}>
                      {t("bud.decline")}
                    </Button>
                    <Button variant="primary" className="min-h-11" disabled={busy} onClick={() => void decide(q.id, true)}>
                      {t("bud.approve")}
                    </Button>
                  </span>
                ) : (
                  <span className={q.status === "approved" ? "text-ok" : "text-bad"}>{t(q.status === "approved" ? "bud.approved" : "bud.declined", { who: q.decidedBy ?? "" })}</span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {error && (
        <p role="alert" className="m-0 text-sm text-bad">
          {error}
        </p>
      )}
      <p aria-live="polite" className="m-0 text-sm text-ok empty:hidden">
        {note}
      </p>
      <div className="flex flex-wrap items-center gap-2 border-t border-line pt-3">
        <span className="min-w-0 flex-1 text-xs text-ink-3">{t("bud.saveNote")}</span>
        {budget && (
          <Button variant="quiet" className="min-h-11" disabled={busy} onClick={() => void remove()}>
            {t("bud.remove")}
          </Button>
        )}
        <Button variant="primary" className="min-h-11" disabled={busy || limit === "" || (!budget && level !== "workspace" && !subject)} onClick={() => void save()}>
          {t("bud.save")}
        </Button>
      </div>
    </aside>
  );
}

function Alerts({ data }: { data: BudgetsData }) {
  const { t, locale } = usePrefs();
  return (
    <section aria-labelledby="bud-alerts" className="rounded-[14px] border border-line bg-panel p-4">
      <h2 id="bud-alerts" className="m-0 text-[15px] font-semibold">
        {t("bud.alerts")}
      </h2>
      {data.alerts.length === 0 ? (
        <p className="mt-2 mb-0 text-sm text-ink-2">{t("bud.noAlerts")}</p>
      ) : (
        <ul className="mt-2 mb-0 flex list-none flex-col p-0">
          {data.alerts.map((a) => (
            <li key={a.id} className="grid grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3 gap-y-0.5 border-b border-line py-2 text-[13px] last:border-b-0 sm:grid-cols-[auto_minmax(0,1fr)_auto]">
              <Chip tone={toneOf(a.threshold)}>{a.threshold}%</Chip>
              <span className="min-w-0 text-ink [overflow-wrap:anywhere]">
                {t("bud.alert", { name: a.name, threshold: a.threshold, spent: money(a.spentUsd, locale, 2), limit: money(a.limitUsd, locale) })}
              </span>
              <span className="col-start-2 font-mono text-[11.5px] text-ink-3 sm:col-start-auto">{when(a.at)}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
