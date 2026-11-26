"use client";

import { useState } from "react";
import { api } from "@/components/create/api";
import { Button } from "@/components/ui/Button";
import { useT } from "@/components/ui/PrefsProvider";
import type { Overview } from "@/lib/connectors/overview";
import { ADAPTER_CONNECTORS, connectorById, DATA_LEVELS, ROUTE_SLOTS, servesCapability, type DataLevel, type Route, type RouteSlot, type RouteTarget } from "@/lib/connectors/registry";
import type { MessageKey } from "@/lib/i18n";
import type { CrewReapplied } from "@/lib/connectors/crew-sync";
import { crewNote, field, statusKey } from "./shared";

// The Routing table: for each agent's task, the model it calls first, the one it falls back to on an error or a
// spent cap, the highest data level its prompts may carry, and its monthly cap. Language rows pick from the models
// the hub runs for the chosen space and are written into the crew's agent profiles with "Apply to the crew".

interface Option {
  value: string;
  label: string;
}

const valueOf = (t: RouteTarget | null) => (t ? `${t.connector}|${t.model}` : "");
const targetOf = (v: string): RouteTarget | null => {
  const i = v.indexOf("|");
  return i > 0 ? { connector: v.slice(0, i), model: v.slice(i + 1) } : null;
};

export function RoutingTable({ data, space, reload }: { data: Overview; space: string; reload: () => Promise<void> }) {
  const t = useT();
  const [rows, setRows] = useState<Route[]>(data.routes);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; bad: boolean } | null>(null);

  function options(slot: RouteSlot): Option[] {
    const tag = (id: string) => {
      const view = data.connectors.find((c) => c.id === id);
      return view && view.status !== "live" ? ` (${t(statusKey(view))})` : "";
    };
    if (slot.capability === "language") {
      return data.connectors
        .filter((c) => c.capability === "language")
        .flatMap((c) => (c.hub?.models ?? []).map((m) => ({ value: `${c.id}|${m}`, label: `${connectorById(c.id)!.name}, ${m}${tag(c.id)}` })));
    }
    return ADAPTER_CONNECTORS.flatMap((c) =>
      c.models.filter((m) => servesCapability(c, m.id, slot.capability)).map((m) => ({ value: `${c.id}|${m.id}`, label: `${c.name}, ${m.label}${tag(c.id)}` })),
    );
  }

  const set = (i: number, patch: Partial<Route>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));

  async function run(fn: () => Promise<string | { text: string; bad: boolean }>) {
    setBusy(true);
    setMessage(null);
    try {
      const out = await fn();
      setMessage(typeof out === "string" ? { text: out, bad: false } : out);
      await reload();
    } catch (e) {
      setMessage({ text: (e as Error).message, bad: true });
    } finally {
      setBusy(false);
    }
  }

  const save = () =>
    run(async () => {
      const out = await api<{ crew?: CrewReapplied }>("/api/connectors/routing", { method: "PUT", body: { routes: rows } });
      const note = crewNote(t, out.crew);
      return { text: [t("conn.routing.saved"), note?.text].filter(Boolean).join(" "), bad: !!note?.bad };
    });
  const apply = () =>
    run(async () => {
      const out = await api<{ synced: { handle: string; action: string }[]; picked: Record<string, { models: string[]; skipped: { message: string }[] }>; blocked: { handle: string; message: string }[] }>(
        "/api/connectors/routing/apply",
        { method: "POST", body: { space } },
      );
      const changed = out.synced.filter((s) => s.action !== "unchanged").length;
      const skipped = Object.values(out.picked).flatMap((p) => p.skipped.map((s) => s.message));
      const text = [t("conn.routing.applied", { n: changed }), ...skipped].join(". ");
      if (!out.blocked.length) return text;
      // A role left with no model to run: not a success, whatever the hub's sync said.
      return { text: `${text}. ${t("conn.crew.blocked", { list: out.blocked.map((b) => `${b.handle}: ${b.message}`).join("; ") })}`, bad: true };
    });

  return (
    <section aria-labelledby="conn-routing" className="flex flex-col gap-3">
      <div>
        <h2 id="conn-routing" className="m-0 text-base font-semibold">
          {t("conn.routing.title")}
        </h2>
        <p className="m-0 mt-1 max-w-prose text-[13px] text-ink-2">{t("conn.routing.note")}</p>
      </div>
      <div className="overflow-x-auto rounded-[14px] border border-line bg-panel">
        <table className="w-full min-w-[880px] border-collapse text-sm">
          <thead>
            <tr className="text-left text-xs uppercase tracking-[0.06em] text-ink-3">
              <th scope="col" className="px-3 py-2.5 font-semibold">{t("conn.routing.task")}</th>
              <th scope="col" className="px-3 py-2.5 font-semibold">{t("conn.routing.primary")}</th>
              <th scope="col" className="px-3 py-2.5 font-semibold">{t("conn.routing.fallback")}</th>
              <th scope="col" className="px-3 py-2.5 font-semibold">{t("conn.routing.level")}</th>
              <th scope="col" className="px-3 py-2.5 font-semibold">{t("conn.routing.cap")}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => {
              const slot = ROUTE_SLOTS.find((s) => s.id === r.slot);
              if (!slot) return null;
              const opts = options(slot);
              const name = `${t(`conn.agent.${slot.agent}` as MessageKey)}, ${t(`conn.task.${slot.task}` as MessageKey)}`;
              const pick = (which: "primary" | "fallback") => {
                const current = valueOf(r[which]);
                const all = current && !opts.some((o) => o.value === current) ? [{ value: current, label: `${current.replace("|", ", ")} (${t("conn.routing.unavailable")})` }, ...opts] : opts;
                return (
                  <select
                    aria-label={t(which === "primary" ? "conn.routing.primaryFor" : "conn.routing.fallbackFor", { task: name })}
                    value={current}
                    onChange={(e) => set(i, { [which]: targetOf(e.target.value) })}
                    className={`${field} w-full`}
                  >
                    <option value="">{t("conn.routing.none")}</option>
                    {all.map((o) => (
                      <option key={o.value} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                );
              };
              return (
                <tr key={r.slot} className="border-t border-line align-middle">
                  <th scope="row" className="px-3 py-2 text-left font-medium">
                    <span className="block">{t(`conn.agent.${slot.agent}` as MessageKey)}</span>
                    <span className="block text-xs font-normal text-ink-2">{t(`conn.task.${slot.task}` as MessageKey)}</span>
                  </th>
                  <td className="px-3 py-2">{pick("primary")}</td>
                  <td className="px-3 py-2">{pick("fallback")}</td>
                  <td className="px-3 py-2">
                    <select aria-label={t("conn.routing.levelFor", { task: name })} value={r.maxLevel} onChange={(e) => set(i, { maxLevel: e.target.value as DataLevel })} className={field}>
                      {DATA_LEVELS.map((l) => (
                        <option key={l} value={l}>
                          {t(`conn.level.${l}` as MessageKey)}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td className="px-3 py-2">
                    <input
                      type="number"
                      min={0}
                      step={1}
                      inputMode="numeric"
                      aria-label={t("conn.routing.capFor", { task: name })}
                      value={r.monthlyCapUsd ?? ""}
                      placeholder={t("conn.noCap")}
                      onChange={(e) => set(i, { monthlyCapUsd: e.target.value === "" ? null : Number(e.target.value) })}
                      className={`${field} w-28`}
                    />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="primary" disabled={busy} onClick={() => void save()} className="min-h-11">
          {t("conn.routing.save")}
        </Button>
        <Button disabled={busy || !space} onClick={() => void apply()} className="min-h-11">
          {t("conn.routing.apply")}
        </Button>
        <span className="text-xs text-ink-3">{t("conn.routing.applyNote")}</span>
      </div>
      <p role="status" aria-live="polite" className={`m-0 min-h-5 text-sm ${message?.bad ? "text-bad" : "text-ink-2"}`}>
        {message?.text}
      </p>
    </section>
  );
}
