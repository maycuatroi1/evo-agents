"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/components/create/api";
import { buttonClass } from "@/components/ui/Button";
import { Chip, ToggleChip, type ChipTone } from "@/components/ui/Chip";
import { useT } from "@/components/ui/PrefsProvider";
import { AUDIT_CATEGORIES, type AuditCategory, type AuditRow } from "@/lib/access/model";
import type { MessageKey } from "@/lib/i18n";
import { CATALOGS } from "@/lib/i18n";
import { field, label, when } from "./shared";

const RESULT_TONE: Record<AuditRow["result"], ChipTone> = { ok: "ok", warn: "warn", bad: "bad" };

function days(n: number): string {
  return new Date(Date.now() - n * 86_400_000).toISOString().slice(0, 10);
}

export function AuditTab() {
  const t = useT();
  const [category, setCategory] = useState<AuditCategory | "all">("all");
  const [q, setQ] = useState("");
  const [from, setFrom] = useState(days(30));
  const [to, setTo] = useState(days(0));
  const [rows, setRows] = useState<AuditRow[] | null>(null);
  const [error, setError] = useState("");

  const query = new URLSearchParams({ ...(category !== "all" ? { category } : {}), ...(q.trim() ? { q: q.trim() } : {}), ...(from ? { from } : {}), ...(to ? { to } : {}) }).toString();
  const load = useCallback(async () => {
    try {
      setRows((await api<{ rows: AuditRow[] }>(`/api/access/audit?${query}`)).rows);
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, [query]);
  useEffect(() => {
    const id = setTimeout(() => void load(), 200);
    return () => clearTimeout(id);
  }, [load]);

  const action = (a: string) => {
    const key = `acc.action.${a.replace(/\./g, "_")}`;
    return key in CATALOGS.en ? t(key as MessageKey) : a;
  };

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <div role="group" aria-label={t("acc.audit.filters")} className="flex flex-wrap gap-2">
          {(["all", ...AUDIT_CATEGORIES] as const).map((c) => (
            <ToggleChip key={c} pressed={category === c} onClick={() => setCategory(c)} className="min-h-11 font-semibold">
              {t(`acc.audit.${c}` as MessageKey)}
            </ToggleChip>
          ))}
        </div>
        <span className="hidden flex-1 lg:block" />
        <label className="sr-only" htmlFor="acc-audit-q">
          {t("acc.audit.search")}
        </label>
        <input id="acc-audit-q" type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("acc.audit.search")} maxLength={100} className={`${field} w-full sm:w-56`} />
        <label className="flex items-center gap-1.5 text-xs text-ink-3">
          {t("acc.audit.from")}
          <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} className={`${field} font-mono text-xs`} />
        </label>
        <label className="flex items-center gap-1.5 text-xs text-ink-3">
          {t("acc.audit.to")}
          <input type="date" value={to} onChange={(e) => setTo(e.target.value)} className={`${field} font-mono text-xs`} />
        </label>
        <a href={`/api/access/audit?${query}${query ? "&" : ""}format=csv`} download className={buttonClass("ghost", "md", "min-h-11")}>
          {t("acc.audit.export")}
        </a>
      </div>
      {error && (
        <p role="alert" className="m-0 text-sm text-bad">
          {error}
        </p>
      )}
      <div className="overflow-hidden rounded-[14px] border border-line bg-panel">
        <div aria-hidden className="hidden grid-cols-[150px_minmax(0,1fr)_minmax(0,2.4fr)_minmax(0,1fr)] gap-3 border-b border-line px-4 py-2.5 md:grid">
          {(["time", "actor", "action", "result"] as const).map((c) => (
            <span key={c} className={label}>
              {t(`acc.col.${c}` as MessageKey)}
            </span>
          ))}
        </div>
        <ul aria-label={t("acc.tab.audit")} className="m-0 list-none p-0">
          {(rows ?? []).map((r) => (
            <li
              key={r.id}
              className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 border-b border-line px-4 py-2.5 last:border-b-0 md:grid-cols-[150px_minmax(0,1fr)_minmax(0,2.4fr)_minmax(0,1fr)]"
            >
              <span className="font-mono text-[11.5px] text-ink-3">{when(r.at)}</span>
              <span className="text-[13px] font-semibold md:order-none">{r.actorName}</span>
              <span className="col-span-2 min-w-0 text-[13px] text-ink-2 md:col-span-1">
                <span className="block font-semibold text-ink">{action(r.action)}</span>
                <span className="block text-xs text-ink-3 [overflow-wrap:anywhere]">{r.target}</span>
              </span>
              <span className="col-span-2 md:col-span-1">
                <Chip tone={RESULT_TONE[r.result]}>{t(`acc.result.${r.result}` as MessageKey)}</Chip>
              </span>
            </li>
          ))}
        </ul>
        {rows && rows.length === 0 && <p className="m-0 px-4 py-3 text-sm text-ink-2">{t("acc.audit.none")}</p>}
      </div>
      <p className="m-0 text-xs text-ink-3">{t("acc.audit.foot")}</p>
    </div>
  );
}
