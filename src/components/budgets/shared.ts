import type { ChipTone } from "@/components/ui/Chip";
import type { Locale } from "@/lib/i18n";

// What the tabs of the Budgets screen share: the money format, and the tone a share of the limit takes.

export function money(usd: number, locale: Locale, digits = 0): string {
  return `${usd.toLocaleString(locale === "vi" ? "vi-VN" : "en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })} USD`;
}

/** At or past the limit, past 80%, past half, under half. */
export function toneOf(percent: number): ChipTone {
  return percent >= 100 ? "bad" : percent >= 80 ? "warn" : percent >= 50 ? "signal" : "ok";
}

export const BAR: Record<ChipTone, string> = { bad: "bg-bad", warn: "bg-warn", signal: "bg-signal", ok: "bg-ok", neutral: "bg-ink-3" };

/** The bar's scale runs to 120% of the limit, so an overrun shows past the 100% tick. */
export const SCALE = 120;

/** A text field of the screen: the field token is a border colour (3:1 on the panel), not a fill. */
export const input = "min-h-11 rounded-[10px] border border-field bg-panel-2 px-3 text-sm text-ink";
