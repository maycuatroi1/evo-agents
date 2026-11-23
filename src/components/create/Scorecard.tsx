"use client";

import { ANGLE_CRITERIA, MAX_SCORE, PASS_MARK, scoreTotal } from "@/lib/create/flow";

/** The seven Angle criteria, 1 to 5 each; the total opens Translate and Execute at PASS_MARK. */
export function Scorecard({ scores, onChange }: { scores: Record<string, number>; onChange: (s: Record<string, number>) => void }) {
  const total = scoreTotal(scores);
  const sum = ANGLE_CRITERIA.reduce((n, c) => n + (scores[c.key] ?? 0), 0);
  return (
    <fieldset className="mt-4 rounded-[var(--radius-card)] border border-line bg-surface p-4">
      <legend className="px-1 font-semibold">Angle scorecard</legend>
      <ul className="space-y-2">
        {ANGLE_CRITERIA.map((c) => (
          <li key={c.key} className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-sm">{c.label}</span>
            <span role="radiogroup" aria-label={c.label} className="inline-flex gap-1">
              {[1, 2, 3, 4, 5].map((n) => (
                <button
                  key={n}
                  type="button"
                  role="radio"
                  aria-checked={scores[c.key] === n}
                  onClick={() => onChange({ ...scores, [c.key]: n })}
                  className={`h-8 w-8 rounded-full text-sm ${scores[c.key] === n ? "bg-accent text-white" : "border border-line"}`}
                >
                  {n}
                </button>
              ))}
            </span>
          </li>
        ))}
      </ul>
      <p className={`mt-3 text-sm font-medium ${total !== null && total >= PASS_MARK ? "text-green-700" : "text-red-600"}`} aria-live="polite">
        {total === null
          ? `${sum}/${MAX_SCORE} so far: score every criterion`
          : total >= PASS_MARK
            ? `${total}/${MAX_SCORE}: Translate and Execute open once saved`
            : `${total}/${MAX_SCORE}: under ${PASS_MARK}, Translate and Execute stay locked`}
      </p>
    </fieldset>
  );
}
