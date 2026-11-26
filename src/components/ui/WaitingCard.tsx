"use client";

import type { ReactNode } from "react";
import { useT } from "./PrefsProvider";

/**
 * A point where the crew waits for a person: a gate under 28, a masked prompt to send, a sign-off. Warn when
 * something needs fixing first, signal when it only needs a yes.
 */
export function WaitingCard({ tone = "warn", title, children, actions }: { tone?: "warn" | "signal"; title?: string; children: ReactNode; actions?: ReactNode }) {
  const t = useT();
  const label = title ?? t("waiting.title");
  return (
    <div
      role="region"
      aria-label={label}
      className={`flex flex-col gap-2.5 rounded-xl border p-3.5 ${tone === "warn" ? "border-warn bg-warn-soft" : "border-signal bg-signal-soft"}`}
    >
      <div className={`font-mono text-[11px] uppercase tracking-[.08em] ${tone === "warn" ? "text-warn" : "text-signal-ink"}`}>{label}</div>
      <div className="leading-relaxed text-ink">{children}</div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>
  );
}
