"use client";

import { useEffect, useState } from "react";
import { api } from "@/components/create/api";
import type { Metric, Probe, TeamRow } from "@/lib/dashboard/metrics";
import type { SpaceOption } from "./SpacePage";
import { card, SpaceSelect, useSpace } from "./SpaceSelect";

interface View {
  metrics: Metric[];
  currency: string | null;
  teams: TeamRow[];
  sla: { ready: boolean; share: number; probes: Probe[] };
  dlp: { blocked: number; redacted: number; byKind: Record<string, number> } | null;
  campaigns: number;
}

function show(v: number | null, unit: Metric["unit"], currency: string | null) {
  if (v === null) return "n/a";
  if (unit === "ratio") return `${Math.round(v * 1000) / 10}%`;
  if (unit === "hours") return `${v} h`;
  return `${v.toLocaleString()} ${currency ?? ""}`.trim();
}

export function Dashboard({ spaces }: { spaces: SpaceOption[] }) {
  const { slug, setSlug } = useSpace(spaces);
  const [view, setView] = useState<View | null>(null);
  const [message, setMessage] = useState("");

  useEffect(() => {
    if (!slug) return;
    setMessage("");
    api<View>(`/api/spaces/${slug}/dashboard`)
      .then(setView)
      .catch((e: Error) => (setView(null), setMessage(e.message)));
  }, [slug]);

  return (
    <div className="mt-4 space-y-4">
      <SpaceSelect spaces={spaces} value={slug} onChange={setSlug} />
      {message && <p className="text-sm text-muted">{message}</p>}
      {view && (
        <>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {view.metrics.map((m) => (
              <div key={m.key} className={card}>
                <p className="text-sm text-muted">{m.label}</p>
                <p className="mt-1 text-2xl font-semibold">{show(m.current, m.unit, view.currency)}</p>
                <p className="text-sm text-muted">
                  First week: {show(m.baseline, m.unit, view.currency)}
                  {m.improved !== null && (m.improved ? ", better" : ", worse")}
                </p>
              </div>
            ))}
          </div>
          <div className={card}>
            <h2 className="font-semibold">Teams</h2>
            <table className="mt-2 w-full text-sm">
              <thead className="text-left text-muted">
                <tr>
                  <th>Team</th>
                  <th>Campaigns</th>
                  <th>Hours to concept</th>
                  <th>First-round approval</th>
                  <th>Template reuse</th>
                </tr>
              </thead>
              <tbody>
                {view.teams.map((t) => (
                  <tr key={t.team} className="border-t border-line">
                    <td>{t.team}</td>
                    <td>{t.campaigns}</td>
                    <td>{show(t.hoursToFirstConcept, "hours", null)}</td>
                    <td>{show(t.firstRoundApproval, "ratio", null)}</td>
                    <td>{show(t.templateReuse, "ratio", null)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            <div className={card}>
              <h2 className="font-semibold">SLA readiness: {view.sla.ready ? "ready" : "not ready"}</h2>
              <ul className="mt-2 text-sm">
                {view.sla.probes.map((p) => (
                  <li key={p.name}>
                    {p.name}: {p.ok ? `up, ${p.ms} ms` : "down"}
                  </li>
                ))}
              </ul>
            </div>
            <div className={card}>
              <h2 className="font-semibold">DLP</h2>
              {view.dlp ? (
                <ul className="mt-2 text-sm">
                  <li>Blocked: {view.dlp.blocked}</li>
                  <li>Redacted: {view.dlp.redacted}</li>
                  {Object.entries(view.dlp.byKind).map(([k, n]) => (
                    <li key={k} className="text-muted">
                      {k}: {n} blocked
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-2 text-sm text-muted">The hub did not give the counts.</p>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
