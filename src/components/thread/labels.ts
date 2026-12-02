import type { CriterionKey, FormatKey, SopKey, StepKey } from "@/lib/create/flow";
import type { DlpKind } from "@/lib/dlp-kinds";
import type { MessageKey, Translate } from "@/lib/i18n";
import type { Tier } from "@/lib/review/signoff";

// The words of the flow's own keys, in the reader's language: steps, formats, SOPs, criteria, gates, tiers, DLP
// kinds and the crew's status. A key the catalog does not know shows as written.

function label(t: Translate, key: string, fallback: string): string {
  const text = t(key as MessageKey);
  return text === undefined || text === key ? fallback : text;
}

export const stepLabel = (t: Translate, s: StepKey) => label(t, `step.${s}`, s);
export const formatLabel = (t: Translate, f: FormatKey | string) => label(t, `format.${f}`, f);
export const sopLabel = (t: Translate, s: SopKey | string) => label(t, `sop.${s}`, s);
export const criterionLabel = (t: Translate, c: CriterionKey | string) => label(t, `criterion.${c}`, c);
export const tierLabel = (t: Translate, tier: Tier | string) => label(t, `tier.${tier}`, tier);
/** A level of a sign-off chain: the catalog's word for the three default levels, else the label the chain gives it. */
export const levelLabel = (t: Translate, key: string, given?: string | null) => label(t, `tier.${key}`, given || key);
export const kindLabel = (t: Translate, k: DlpKind | string) => label(t, `dlp.kind.${k}`, k);
export const gateLabel = (t: Translate, g: string, fallback: string) => label(t, `gate.${g}`, fallback);
export const crewStatusLabel = (t: Translate, s: string) => label(t, `crew.status.${s}`, s);

/** "09:12", in the reader's clock. */
export function clock(at: number | string | null | undefined): string {
  if (at === null || at === undefined) return "";
  const d = new Date(at);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}
