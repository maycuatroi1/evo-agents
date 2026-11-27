"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { api } from "@/components/create/api";
import { Chip, ToggleChip } from "@/components/ui/Chip";
import { useT } from "@/components/ui/PrefsProvider";
import type { ConnectorView, Overview } from "@/lib/connectors/overview";
import { CAPABILITIES, CONNECTORS, connectorById, type Capability } from "@/lib/connectors/registry";
import type { MessageKey } from "@/lib/i18n";
import { ConnectorDetail } from "./ConnectorDetail";
import { RoutingTable } from "./RoutingTable";
import { field, STATUS, statusKey, usd } from "./shared";

// The Connectors screen: three tabs over one overview the server reads (GET /api/connectors). Connectors lists every
// outside model by capability with its status, Routing says which model each agent's task calls, Usage shows the
// month's spend and what the DLP policy masked or blocked before each call.

type Tab = "list" | "routing" | "usage";
const TABS: { id: Tab; key: MessageKey }[] = [
  { id: "list", key: "conn.tab.list" },
  { id: "routing", key: "conn.tab.routing" },
  { id: "usage", key: "conn.tab.usage" },
];

export function ConnectorsScreen({ hubUrl }: { hubUrl: string }) {
  const t = useT();
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<Tab>("list");
  const [space, setSpace] = useState("");
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const load = useCallback(async () => {
    try {
      const out = await api<Overview>(`/api/connectors${space ? `?space=${encodeURIComponent(space)}` : ""}`);
      setData(out);
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, [space]);
  useEffect(() => {
    void load();
  }, [load]);

  const spaces = useMemo(() => data?.connectors[0]?.spaces ?? [], [data]);
  useEffect(() => {
    if (!space && spaces[0]) setSpace(spaces[0].slug);
  }, [space, spaces]);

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
      <div className="flex flex-wrap items-center gap-3">
        <div role="tablist" aria-label={t("conn.views")} onKeyDown={onTabKey} className="inline-flex rounded-[12px] border border-line-2 p-1">
          {TABS.map((x, i) => (
            <button
              key={x.id}
              ref={(el) => {
                tabRefs.current[i] = el;
              }}
              type="button"
              role="tab"
              id={`conn-tab-${x.id}`}
              aria-selected={tab === x.id}
              aria-controls={`conn-panel-${x.id}`}
              tabIndex={tab === x.id ? 0 : -1}
              onClick={() => setTab(x.id)}
              className={`min-h-11 cursor-pointer rounded-[9px] px-4 text-sm font-semibold transition-colors duration-150 motion-reduce:transition-none ${
                tab === x.id ? "bg-panel-2 text-ink" : "text-ink-2 hover:bg-hover hover:text-ink"
              }`}
            >
              {t(x.key)}
            </button>
          ))}
        </div>
        {spaces.length > 0 && (
          <label className="flex items-center gap-2 text-sm text-ink-2">
            {t("conn.space")}
            <select value={space} onChange={(e) => setSpace(e.target.value)} className={field}>
              {spaces.map((s) => (
                <option key={s.slug} value={s.slug}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
        )}
        {data && (
          <span className="text-xs text-ink-3">
            {t("conn.gateway", { state: t(`conn.gateway.${data.gateway}` as MessageKey) })}
            {!data.vaultReady && `. ${t("conn.vaultOff")}`}
          </span>
        )}
      </div>
      {error && (
        <p role="alert" className="m-0 text-sm text-bad">
          {error}
        </p>
      )}
      {!data ? (
        !error && <p className="m-0 text-ink-2">{t("conn.loading")}</p>
      ) : (
        <div role="tabpanel" id={`conn-panel-${tab}`} aria-labelledby={`conn-tab-${tab}`}>
          {tab === "list" && <ConnectorList data={data} space={space} hubUrl={hubUrl} reload={load} />}
          {tab === "routing" && <RoutingTable data={data} space={space} reload={load} />}
          {tab === "usage" && <UsageView data={data} />}
        </div>
      )}
    </div>
  );
}

const GROUP_NOTE: Record<Capability, MessageKey> = {
  language: "conn.group.language",
  image: "conn.group.image",
  video: "conn.group.video",
  voice: "conn.group.voice",
  music: "conn.group.music",
  aggregator: "conn.group.aggregator",
};

function ConnectorList({ data, space, hubUrl, reload }: { data: Overview; space: string; hubUrl: string; reload: () => Promise<void> }) {
  const t = useT();
  const [cap, setCap] = useState<Capability | "all">("all");
  const [sel, setSel] = useState(data.connectors[0]?.id ?? "");
  const selected = data.connectors.find((c) => c.id === sel) ?? data.connectors[0];
  const groups = CAPABILITIES.filter((k) => cap === "all" || cap === k).map((k) => ({ k, items: data.connectors.filter((c) => c.capability === k) }));
  return (
    <div className="flex flex-col gap-4">
      <div role="group" aria-label={t("conn.capabilities")} className="flex flex-wrap gap-2">
        {(["all", ...CAPABILITIES] as const).map((k) => (
          <ToggleChip key={k} pressed={cap === k} onClick={() => setCap(k)} className="min-h-11">
            {t(`conn.cap.${k}` as MessageKey)} {k === "all" ? data.connectors.length : data.connectors.filter((c) => c.capability === k).length}
          </ToggleChip>
        ))}
      </div>
      <p className="m-0 max-w-prose text-[13px] text-ink-2">{t("conn.listNote")}</p>
      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_400px]">
        <div aria-label={t("conn.list")} role="region" className="flex flex-col gap-5">
          {groups.map((g) => (
            <section key={g.k} aria-labelledby={`conn-group-${g.k}`}>
              <h2 id={`conn-group-${g.k}`} className="m-0 mb-2 text-xs font-semibold uppercase tracking-[0.06em] text-ink-3">
                {t(`conn.cap.${g.k}` as MessageKey)} <span className="font-normal normal-case tracking-normal">{t(GROUP_NOTE[g.k])}</span>
              </h2>
              <ul className="m-0 grid list-none gap-2.5 p-0 [grid-template-columns:repeat(auto-fill,minmax(230px,1fr))]">
                {g.items.map((c) => (
                  <li key={c.id}>
                    <ConnectorCard c={c} on={selected?.id === c.id} pick={() => setSel(c.id)} />
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
        {selected && <ConnectorDetail key={selected.id} c={selected} space={space} hubUrl={hubUrl} reload={reload} />}
      </div>
    </div>
  );
}

function ConnectorCard({ c, on, pick }: { c: ConnectorView; on: boolean; pick: () => void }) {
  const t = useT();
  const reg = connectorById(c.id)!;
  const models = reg.route === "adapter" ? reg.models.map((m) => m.label).join(", ") : c.hub?.models.length ? t("conn.hubModels", { n: c.hub.models.length }) : t("conn.viaHub");
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={pick}
      className={`flex min-h-11 w-full cursor-pointer flex-col gap-2 rounded-[14px] border bg-panel p-3.5 text-left transition-colors duration-150 motion-reduce:transition-none ${
        on ? "border-signal shadow-[0_0_0_3px_var(--color-signal-soft)]" : "border-line hover:border-ink-3"
      }`}
    >
      <span className="flex items-center gap-2.5">
        <span aria-hidden className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-panel-2 font-mono text-[11px] font-semibold">
          {reg.mark}
        </span>
        <span className="min-w-0">
          <span className="block truncate font-semibold">{reg.name}</span>
          <span className="block truncate text-xs text-ink-2">{models}</span>
        </span>
      </span>
      <span className="flex flex-wrap items-center gap-1.5">
        <Chip tone={STATUS[c.status].tone} dot>
          {t(statusKey(c))}
        </Chip>
        <Chip mono>{c.governance.region ?? reg.region}</Chip>
      </span>
    </button>
  );
}

function UsageView({ data }: { data: Overview }) {
  const t = useT();
  const rows = useMemo(() => [...data.usage].sort((a, b) => b.spentUsd - a.spentUsd), [data.usage]);
  const top = Math.max(1, ...rows.map((r) => r.spentUsd));
  const total = rows.reduce((n, r) => n + r.spentUsd, 0);
  const name = (id: string) => CONNECTORS.find((c) => c.id === id)?.name ?? id;
  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <section aria-labelledby="conn-spend" className="rounded-[14px] border border-line bg-panel p-4">
        <h2 id="conn-spend" className="m-0 text-base font-semibold">
          {t("conn.usage.spend", { month: data.month })}
        </h2>
        {rows.length === 0 ? (
          <p className="mt-3 text-sm text-ink-2">{t("conn.usage.none")}</p>
        ) : (
          <ul className="m-0 mt-3 flex list-none flex-col gap-2.5 p-0">
            {rows.map((r) => (
              <li key={r.connector} className="grid grid-cols-[140px_minmax(0,1fr)_auto] items-center gap-3 text-sm">
                <span className="truncate">{name(r.connector)}</span>
                <span aria-hidden className="h-2 rounded-full bg-panel-2">
                  <span className="block h-2 rounded-full bg-signal" style={{ width: `${Math.round((r.spentUsd / top) * 100)}%` }} />
                </span>
                <span className="font-mono text-xs">{usd(r.spentUsd)}</span>
              </li>
            ))}
          </ul>
        )}
        <p className="m-0 mt-3 font-mono text-xs text-ink-3">{t("conn.usage.total", { total: usd(total) })}</p>
      </section>
      <section aria-labelledby="conn-dlp" className="rounded-[14px] border border-line bg-panel p-4">
        <h2 id="conn-dlp" className="m-0 text-base font-semibold">
          {t("conn.usage.dlp")}
        </h2>
        <table className="mt-3 w-full border-collapse text-sm">
          <thead>
            <tr className="text-left text-xs uppercase tracking-[0.06em] text-ink-3">
              <th scope="col" className="py-2 font-semibold">{t("conn.usage.connector")}</th>
              <th scope="col" className="py-2 text-right font-semibold">{t("conn.usage.calls")}</th>
              <th scope="col" className="py-2 text-right font-semibold">{t("conn.usage.masked")}</th>
              <th scope="col" className="py-2 text-right font-semibold">{t("conn.usage.blocked")}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.connector} className="border-t border-line">
                <th scope="row" className="py-2 text-left font-medium">{name(r.connector)}</th>
                <td className="py-2 text-right font-mono">{r.calls.toLocaleString("en-US")}</td>
                <td className={`py-2 text-right font-mono ${r.masked ? "text-warn" : ""}`}>{r.masked}</td>
                <td className={`py-2 text-right font-mono ${r.blocked ? "text-bad" : ""}`}>{r.blocked}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {rows.length === 0 && <p className="mt-3 text-sm text-ink-2">{t("conn.usage.none")}</p>}
      </section>
    </div>
  );
}
