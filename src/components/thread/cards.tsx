"use client";

import { useState } from "react";
import { ANGLE_CRITERIA, MAX_SCORE, PASS_MARK, scoreTotal } from "@/lib/create/flow";
import { Button } from "../ui/Button";
import { useT } from "../ui/PrefsProvider";
import { criterionLabel } from "./labels";

// The generative UI of the thread: what the angle's tool calls render as, inside the chat. The options are cards a
// person picks from; the scorecard shows each criterion's dots, the total and the 28 mark.

export interface Option {
  key: string;
  text: string;
  est?: number;
}

export function AngleOptionsCard({ options, chosen, onPick, disabled }: { options: Option[]; chosen: string | null; onPick?: (key: string) => void; disabled?: boolean }) {
  const t = useT();
  return (
    <div role="group" aria-label={t("angle.options")} className="mt-2.5 grid gap-2 [grid-template-columns:repeat(auto-fit,minmax(180px,1fr))]">
      {options.map((o) => {
        const on = o.key === chosen;
        return (
          <button
            key={o.key}
            type="button"
            aria-pressed={on}
            disabled={disabled || !onPick}
            onClick={() => onPick?.(o.key)}
            className={`flex min-h-11 cursor-pointer flex-col gap-2 rounded-xl border p-3 text-left transition-colors duration-150 disabled:cursor-default ${
              on ? "border-signal bg-signal-soft" : "border-line bg-panel hover:bg-hover"
            }`}
          >
            <span className="flex items-center justify-between gap-2">
              <span className={`font-mono text-xs font-semibold ${on ? "text-signal-ink" : "text-ink-2"}`}>{o.key}</span>
              {o.est !== undefined && <span className="font-mono text-[11px] text-ink-3">{t("angle.est", { n: o.est })}</span>}
            </span>
            <span className="font-serif text-[15px] leading-snug text-ink">{o.text}</span>
          </button>
        );
      })}
    </div>
  );
}

function Dots({ value, label }: { value: number | undefined; label: string }) {
  const t = useT();
  return (
    <span role="img" aria-label={value ? t("score.of5", { label, n: value }) : t("score.unscored", { label })} className="inline-flex gap-1">
      {[1, 2, 3, 4, 5].map((n) => (
        <span key={n} aria-hidden className={`h-2 w-2 rounded-full ${value !== undefined && n <= value ? "bg-ink-2" : "bg-line-2"}`} />
      ))}
    </span>
  );
}

function Total({ total, sum }: { total: number | null; sum: number }) {
  const t = useT();
  const shown = total ?? sum;
  const pass = total !== null && total >= PASS_MARK;
  return (
    <div className="flex min-w-[160px] flex-col gap-1.5">
      <div className="flex items-baseline justify-between gap-3">
        <span className="font-mono text-xl font-semibold">
          {shown}
          <span className="text-sm text-ink-3">/{MAX_SCORE}</span>
        </span>
        <span className={`font-mono text-[11px] ${pass ? "text-signal-ink" : "text-warn"}`}>{t("score.gate", { n: PASS_MARK })}</span>
      </div>
      <div aria-hidden className="relative h-1.5 rounded-full bg-line">
        <div className={`h-1.5 rounded-full ${pass ? "bg-signal" : "bg-warn"}`} style={{ width: `${Math.round((shown / MAX_SCORE) * 1000) / 10}%` }} />
        <span className="absolute -top-1 h-3.5 w-0.5 bg-ink" style={{ left: `${(PASS_MARK / MAX_SCORE) * 100}%` }} />
      </div>
    </div>
  );
}

/** A scorecard as it was saved, in the thread. */
export function ScoreCard({
  scores,
  notes,
  chosen,
  total,
  by,
}: {
  scores: Record<string, number | undefined>;
  notes: Record<string, string>;
  chosen: string | null;
  total: number | null;
  by: string | null;
}) {
  const t = useT();
  const sum = ANGLE_CRITERIA.reduce((n, c) => n + (scores[c.key] ?? 0), 0);
  return (
    <div className="mt-2.5 rounded-xl border border-line bg-panel p-3.5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="font-semibold">{chosen ? t("score.titleOf", { key: chosen }) : t("score.title")}</div>
          {by && <div className="text-xs text-ink-3">{t("score.by", { name: by })}</div>}
        </div>
        <Total total={total} sum={sum} />
      </div>
      <ul className="m-0 mt-3 flex list-none flex-col gap-2 p-0">
        {ANGLE_CRITERIA.map((c) => (
          <li key={c.key} className="grid items-center gap-x-3 gap-y-1 text-[13px] sm:grid-cols-[1fr_auto_1fr]">
            <span>{criterionLabel(t, c.key)}</span>
            <Dots value={scores[c.key]} label={criterionLabel(t, c.key)} />
            <span className="text-xs text-ink-3">{notes[c.key] ?? ""}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** The scorecard a person fills in, in the thread: seven criteria from 1 to 5 and a note each, saved on the angle. */
export function ScoreEditor({
  initial,
  initialNotes,
  chosen,
  onSave,
  onClose,
  disabled,
}: {
  initial: Record<string, number>;
  initialNotes: Record<string, string>;
  chosen: string | null;
  onSave: (scores: Record<string, number>, notes: Record<string, string>) => Promise<void>;
  onClose: () => void;
  disabled?: boolean;
}) {
  const t = useT();
  const [scores, setScores] = useState<Record<string, number>>(initial);
  const [notes, setNotes] = useState<Record<string, string>>(initialNotes);
  const [busy, setBusy] = useState(false);
  const total = scoreTotal(scores);
  const sum = ANGLE_CRITERIA.reduce((n, c) => n + (scores[c.key] ?? 0), 0);
  return (
    <form
      aria-label={t("score.edit")}
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        try {
          await onSave(scores, notes);
        } finally {
          setBusy(false);
        }
      }}
      className="rounded-xl border border-line-2 bg-panel p-3.5"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="font-semibold">{chosen ? t("score.titleOf", { key: chosen }) : t("score.title")}</div>
          <div className="text-xs text-ink-3">{t("score.hint", { mark: PASS_MARK, max: MAX_SCORE })}</div>
        </div>
        <Total total={total} sum={sum} />
      </div>
      <ul className="m-0 mt-3 flex list-none flex-col gap-3 p-0">
        {ANGLE_CRITERIA.map((c) => {
          const name = criterionLabel(t, c.key);
          return (
            <li key={c.key} className="flex flex-col gap-1.5">
              <span className="text-[13px]">{name}</span>
              <div className="flex flex-wrap items-center gap-2">
                <span role="radiogroup" aria-label={name} className="inline-flex gap-1">
                  {[1, 2, 3, 4, 5].map((n) => (
                    <button
                      key={n}
                      type="button"
                      role="radio"
                      aria-checked={scores[c.key] === n}
                      aria-label={t("score.point", { n })}
                      onClick={() => setScores({ ...scores, [c.key]: n })}
                      className={`h-11 w-11 cursor-pointer rounded-lg font-mono text-sm transition-colors duration-150 sm:h-9 sm:w-9 ${
                        scores[c.key] === n ? "bg-signal text-on-signal" : "border border-line-2 hover:bg-hover"
                      }`}
                    >
                      {n}
                    </button>
                  ))}
                </span>
                <label className="min-w-[160px] flex-1">
                  <span className="sr-only">{t("score.note", { label: name })}</span>
                  <input
                    value={notes[c.key] ?? ""}
                    maxLength={160}
                    onChange={(e) => setNotes({ ...notes, [c.key]: e.target.value })}
                    placeholder={t("score.notePlaceholder")}
                    className="h-11 w-full rounded-lg border border-line bg-field px-2.5 text-[13px] sm:h-9"
                  />
                </label>
              </div>
            </li>
          );
        })}
      </ul>
      <p aria-live="polite" className={`mb-0 mt-3 text-[13px] ${total !== null && total >= PASS_MARK ? "text-ok" : "text-warn"}`}>
        {total === null
          ? t("score.partial", { sum, max: MAX_SCORE })
          : total >= PASS_MARK
            ? t("score.passes", { total, max: MAX_SCORE })
            : t("score.under", { total, max: MAX_SCORE, mark: PASS_MARK })}
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        <Button type="submit" variant="primary" disabled={disabled || busy || total === null}>
          {t("score.save")}
        </Button>
        <Button onClick={onClose}>{t("action.close")}</Button>
      </div>
    </form>
  );
}
