import type { ButtonHTMLAttributes, ReactNode } from "react";

export type ChipTone = "neutral" | "signal" | "warn" | "ok" | "bad";

const TONES: Record<ChipTone, string> = {
  neutral: "border border-line-2 text-ink-2",
  signal: "bg-signal-soft text-signal-ink",
  warn: "bg-warn-soft text-warn",
  ok: "border border-line-2 text-ok",
  bad: "bg-bad-soft text-bad",
};

/** A status or label chip. A dot may lead it, but the words always carry the meaning. */
export function Chip({ tone = "neutral", dot = false, mono = false, children }: { tone?: ChipTone; dot?: boolean; mono?: boolean; children: ReactNode }) {
  return (
    <span className={`inline-flex h-7 items-center gap-2 rounded-full px-3 text-xs font-semibold ${mono ? "font-mono font-medium" : ""} ${TONES[tone]}`}>
      {dot && <span aria-hidden className="h-[7px] w-[7px] rounded-full bg-current" />}
      {children}
    </span>
  );
}

/** A chip that turns on and off, like the SOP picker of Home. */
export function ToggleChip({ pressed, className = "", ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { pressed: boolean }) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      className={`h-[34px] cursor-pointer rounded-full border px-3 text-[13px] font-medium transition-colors duration-150 ${
        pressed ? "border-signal bg-signal-soft text-signal-ink" : "border-line-2 bg-transparent text-ink-2 hover:bg-hover hover:text-ink"
      } ${className}`}
      {...rest}
    />
  );
}
