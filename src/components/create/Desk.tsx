"use client";

import { useCallback, useEffect, useState } from "react";
import { CREATE_STEPS, LOCKED_STEPS, gateOf, sopOf, type StepKey } from "@/lib/create/flow";
import { Artboard } from "./Artboard";
import { Composer } from "./Composer";
import { Scorecard } from "./Scorecard";
import { api } from "./api";
import type { View } from "./types";

/** The central creative desk of one campaign: its SOP run through the six C.R.E.A.T.E steps. */
export function Desk({ id }: { id: string }) {
  const [view, setView] = useState<View | null>(null);
  const [step, setStep] = useState<StepKey>("context");
  const [notes, setNotes] = useState("");
  const [scores, setScores] = useState<Record<string, number>>({});
  const [status, setStatus] = useState("");

  const load = useCallback(async () => {
    try {
      setView(await api<View>(`/api/campaigns/${id}`));
    } catch (e) {
      setStatus((e as Error).message);
    }
  }, [id]);
  useEffect(() => {
    void load();
  }, [load]);

  const saved = view?.steps.find((s) => s.step === step);
  useEffect(() => {
    setNotes(typeof saved?.payload.notes === "string" ? saved.payload.notes : "");
    setScores((saved?.payload.scores as Record<string, number>) ?? {});
  }, [saved]);

  if (!view) return <p className="text-muted">{status || "Loading"}</p>;
  const angle = view.steps.find((s) => s.step === "angle")?.score ?? null;
  const gate = gateOf(step, angle);
  const sop = sopOf(view.campaign.sop);

  async function save() {
    setStatus("");
    try {
      const payload = step === "angle" ? { notes, scores } : { notes };
      await api(`/api/campaigns/${id}/steps/${step}`, { method: "PUT", body: { payload } });
      setStatus("Saved");
      await load();
    } catch (e) {
      setStatus((e as Error).message);
    }
  }

  return (
    <div>
      <p className="text-sm text-muted">{sop?.label ?? view.campaign.sop}</p>
      <h1 className="text-2xl font-semibold">{view.campaign.title}</h1>
      <ol role="tablist" aria-label="C.R.E.A.T.E steps" className="mt-4 flex flex-wrap gap-1">
        {CREATE_STEPS.map((s, i) => {
          const locked = gateOf(s.key, angle).locked;
          return (
            <li key={s.key}>
              <button
                type="button"
                role="tab"
                aria-selected={s.key === step}
                onClick={() => setStep(s.key)}
                className={`rounded-full px-3 py-1 text-sm ${s.key === step ? "bg-accent text-on-accent" : "border border-line bg-surface"}`}
              >
                {i + 1}. {s.label}
                {locked ? " (locked)" : ""}
              </button>
            </li>
          );
        })}
      </ol>
      <div className="mt-4 grid gap-6 xl:grid-cols-[1fr_360px]">
        <div>
          <p className="text-sm text-muted">{CREATE_STEPS.find((s) => s.key === step)?.hint}</p>
          {gate.locked && (
            <p role="status" className="mt-3 rounded-lg bg-bad-soft p-3 text-sm text-bad">
              Locked: {gate.reason}.
            </p>
          )}
          <textarea
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            disabled={gate.locked}
            rows={6}
            aria-label="Step notes"
            className="mt-3 w-full rounded-lg border border-line bg-surface p-3 text-sm disabled:opacity-50"
          />
          {step === "angle" && <Scorecard scores={scores} onChange={setScores} />}
          <div className="mt-3 flex items-center gap-3">
            <button type="button" disabled={gate.locked} onClick={save} className="rounded-full bg-accent px-4 py-1.5 text-on-accent disabled:opacity-40">
              Save step
            </button>
            <span className="text-sm text-muted" aria-live="polite">
              {status}
            </span>
          </div>
          {LOCKED_STEPS.includes(step) && !gate.locked && (
            <Artboard
              campaign={id}
              formats={sop?.formats ?? ["kv"]}
              versions={view.versions}
              pins={view.pins}
              onChange={load}
            />
          )}
        </div>
        <Composer campaign={id} project={view.campaign.hubProject} step={step} locked={gate.locked} />
      </div>
    </div>
  );
}
