"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/components/create/api";
import { input as field } from "@/components/budgets/shared";
import { Button, buttonClass } from "@/components/ui/Button";
import { usePrefs } from "@/components/ui/PrefsProvider";
import { BLANK_BASELINE, PILOT_METRICS, type PilotBaseline, type PilotReport, type PilotTargets } from "@/lib/pilot/metrics";
import type { PilotRow } from "@/lib/pilot/store";
import { ReportLead, ReportTable } from "./ReportTable";

// The Pilot screen: an admin names the brand spaces and dates of a pilot, types the baseline of the old process and the
// target of each measure (all kept in the database), then reads the measures against them, exports them as CSV or opens
// the printable report.

interface Data {
  pilots: PilotRow[];
  spaces: { id: string; slug: string; name: string }[];
}

interface Draft {
  name: string;
  spaceIds: string[];
  startsOn: string;
  endsOn: string;
  baseline: PilotBaseline;
  prices: string;
  targets: Record<string, string>;
}

const day = (iso: string) => iso.slice(0, 10);
const num = (s: string) => (s.trim() === "" ? null : Number(s));

function draftOf(p: PilotRow | null): Draft {
  const base = p?.baseline ?? BLANK_BASELINE;
  return {
    name: p?.name ?? "",
    spaceIds: p?.spaceIds ?? [],
    startsOn: p ? day(p.startsOn as unknown as string) : "",
    endsOn: p ? day(p.endsOn as unknown as string) : "",
    baseline: base,
    prices: Object.entries(base.outsourcePrice)
      .map(([k, v]) => `${k}=${v}`)
      .join("\n"),
    targets: Object.fromEntries(Object.entries(p?.targets ?? {}).map(([k, v]) => [k, String(v)])),
  };
}

function bodyOf(d: Draft) {
  const outsourcePrice: Record<string, number> = {};
  for (const line of d.prices.split("\n")) {
    const [k, v] = line.split("=");
    if (k?.trim() && v?.trim()) outsourcePrice[k.trim()] = Number(v);
  }
  const targets: PilotTargets = {};
  for (const [k, v] of Object.entries(d.targets)) if (v.trim() !== "") (targets as Record<string, number>)[k] = Number(v);
  return { name: d.name, spaceIds: d.spaceIds, startsOn: d.startsOn, endsOn: d.endsOn, baseline: { ...d.baseline, outsourcePrice }, targets };
}

export function PilotScreen() {
  const { t } = usePrefs();
  const [data, setData] = useState<Data | null>(null);
  const [sel, setSel] = useState<string>("new");
  const [draft, setDraft] = useState<Draft>(draftOf(null));
  const [report, setReport] = useState<PilotReport | null>(null);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async (select?: string) => {
    try {
      const d = await api<Data>("/api/pilots");
      setData(d);
      const id = select ?? (d.pilots[0]?.id ?? "new");
      setSel(id);
      const p = d.pilots.find((x) => x.id === id) ?? null;
      setDraft(draftOf(p));
      setFrom(p ? day(p.startsOn as unknown as string) : "");
      setTo(p ? day(p.endsOn as unknown as string) : "");
    } catch (e) {
      setNotice((e as Error).message);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  const range = `from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`;
  const measure = useCallback(async () => {
    if (sel === "new" || !from || !to) return setReport(null);
    try {
      setReport((await api<{ report: PilotReport }>(`/api/pilots/${sel}?${range}`)).report);
      setNotice("");
    } catch (e) {
      setReport(null);
      setNotice((e as Error).message);
    }
  }, [sel, from, to, range]);
  useEffect(() => {
    void measure();
  }, [measure]);

  async function save() {
    try {
      const out = await api<{ pilot: PilotRow }>(sel === "new" ? "/api/pilots" : `/api/pilots/${sel}`, { method: sel === "new" ? "POST" : "PUT", body: bodyOf(draft) });
      await load(out.pilot.id);
      setNotice(t("pilot.saved"));
    } catch (e) {
      setNotice((e as Error).message);
    }
  }

  const set = (patch: Partial<Draft>) => setDraft((d) => ({ ...d, ...patch }));
  const setBase = (patch: Partial<PilotBaseline>) => setDraft((d) => ({ ...d, baseline: { ...d.baseline, ...patch } }));
  const label = "flex flex-col gap-1 text-sm";

  return (
    <div className="flex flex-col gap-5">
      <h1 className="m-0 text-2xl font-semibold">{t("page.pilot")}</h1>
      {notice && (
        <p role="status" className="m-0 text-sm text-ink-2">
          {notice}
        </p>
      )}
      {data && data.pilots.length === 0 && sel === "new" && <p className="m-0 text-ink-2">{t("pilot.none")}</p>}
      {data && (
        <label className={label}>
          {t("pilot.pick")}
          <select className={field} value={sel} onChange={(e) => void load(e.target.value)}>
            {data.pilots.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
            <option value="new">{t("pilot.new")}</option>
          </select>
        </label>
      )}

      {report && (
        <section aria-labelledby="pilot-report" className="flex flex-col gap-3 rounded-xl border border-line bg-panel p-4">
          <h2 id="pilot-report" className="m-0 text-lg font-semibold">
            {t("pilot.report")}: {report.pilot.name}
          </h2>
          <div className="flex flex-wrap items-end gap-3">
            <label className={label}>
              {t("pilot.from")}
              <input type="date" className={field} value={from} onChange={(e) => setFrom(e.target.value)} />
            </label>
            <label className={label}>
              {t("pilot.to")}
              <input type="date" className={field} value={to} onChange={(e) => setTo(e.target.value)} />
            </label>
            <Button onClick={() => void measure()} className="min-h-11">
              {t("pilot.refresh")}
            </Button>
            <a href={`/api/pilots/${sel}?${range}&format=csv`} download className={buttonClass("ghost", "md", "min-h-11")}>
              {t("pilot.csv")}
            </a>
            <a href={`/pilot/${sel}?${range}`} target="_blank" rel="noreferrer" className={buttonClass("ghost", "md", "min-h-11")}>
              {t("pilot.print")}
            </a>
          </div>
          <ReportLead report={report} />
          <ReportTable report={report} />
        </section>
      )}

      <form
        className="flex flex-col gap-4 rounded-xl border border-line bg-panel p-4"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <div className="grid gap-3 md:grid-cols-3">
          <label className={label}>
            {t("pilot.name")}
            <input className={field} required maxLength={120} value={draft.name} onChange={(e) => set({ name: e.target.value })} />
          </label>
          <label className={label}>
            {t("pilot.starts")}
            <input type="date" className={field} required value={draft.startsOn} onChange={(e) => set({ startsOn: e.target.value })} />
          </label>
          <label className={label}>
            {t("pilot.ends")}
            <input type="date" className={field} required value={draft.endsOn} onChange={(e) => set({ endsOn: e.target.value })} />
          </label>
        </div>
        <fieldset className="m-0 flex flex-wrap gap-3 border-0 p-0">
          <legend className="mb-1 text-sm font-semibold">{t("pilot.spaces")}</legend>
          {data?.spaces.map((s) => (
            <label key={s.id} className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={draft.spaceIds.includes(s.id)} onChange={(e) => set({ spaceIds: e.target.checked ? [...draft.spaceIds, s.id] : draft.spaceIds.filter((x) => x !== s.id) })} />
              {s.name}
            </label>
          ))}
        </fieldset>

        <h2 className="m-0 text-base font-semibold">{t("pilot.baseline")}</h2>
        <div className="grid gap-3 md:grid-cols-3">
          <label className={label}>
            {t("pilot.base.time")}
            <input type="number" min={0} step="any" className={field} value={draft.baseline.timeToConceptHours ?? ""} onChange={(e) => setBase({ timeToConceptHours: num(e.target.value) })} />
          </label>
          <label className={label}>
            {t("pilot.base.rounds")}
            <input type="number" min={0} step="any" className={field} value={draft.baseline.revisionRounds ?? ""} onChange={(e) => setBase({ revisionRounds: num(e.target.value) })} />
          </label>
          <label className={label}>
            {t("pilot.base.concepts")}
            <input type="number" min={0} step="any" className={field} value={draft.baseline.conceptsPerBrief ?? ""} onChange={(e) => setBase({ conceptsPerBrief: num(e.target.value) })} />
          </label>
          <label className={label}>
            {t("pilot.base.currency")}
            <input className={field} maxLength={12} value={draft.baseline.currency} onChange={(e) => setBase({ currency: e.target.value })} />
          </label>
          <label className={label}>
            {t("pilot.base.rate")}
            <input type="number" min={0} step="any" className={field} value={draft.baseline.usdRate ?? ""} onChange={(e) => setBase({ usdRate: num(e.target.value) })} />
          </label>
        </div>
        <label className={label}>
          {t("pilot.base.prices")}
          <textarea rows={4} className={`${field} py-2 font-mono`} value={draft.prices} onChange={(e) => set({ prices: e.target.value })} />
        </label>

        <h2 className="m-0 text-base font-semibold">{t("pilot.targets")}</h2>
        <div className="grid gap-3 md:grid-cols-2">
          {PILOT_METRICS.map((m) => (
            <label key={m.key} className={label}>
              {t(`pilot.m.${m.key}` as const)}
              <input type="number" min={0} step="any" className={field} value={draft.targets[m.key] ?? ""} onChange={(e) => set({ targets: { ...draft.targets, [m.key]: e.target.value } })} />
            </label>
          ))}
        </div>
        <div>
          <Button type="submit" variant="primary" className="min-h-11">
            {t("pilot.save")}
          </Button>
        </div>
      </form>
    </div>
  );
}
