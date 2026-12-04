import type { CriterionState, EvidenceKind, SrsEvidence, SrsEvidenceIn } from "./acceptance-api";

/** The kinds of evidence a writer records, `evo_agents.hub.tables.areas.srs.EVIDENCE_KINDS`, in the order of the picker. */
export const EVIDENCE_KINDS = ["url", "output", "file"] as const satisfies readonly EvidenceKind[];
export const MAX_EVIDENCE = 20; // evo_agents.hub.tables.areas.srs.MAX_EVIDENCE
export const MAX_ENVIRONMENT_CHARS = 200; // MAX_ENVIRONMENT_CHARS of the same file
export const MAX_REF_CHARS = 2_000; // MAX_EVIDENCE_REF_CHARS
export const MAX_NOTE_CHARS = 10_000; // MAX_REVIEW_CHARS

/** A line of the record form: the kind picked and what was typed. */
export type EvidenceDraft = { id: number; kind: EvidenceKind; ref: string };

/** The states that need a person's look first: a failed criterion, then one unchecked, before the done ones. */
export const STATE_ORDER: Record<CriterionState, number> = { failed: 0, unchecked: 1, passed: 2, waived: 3 };

/** `ref` as an http or https URL a link may open; null for any other scheme or a string that is no URL. */
export function evidenceUrl(ref: string): string | null {
  try {
    const url = new URL(ref);
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch {
    return null;
  }
}

/** The host of a URL, to name a link chip; the whole text when it is no URL. */
export function evidenceHost(ref: string): string {
  const url = evidenceUrl(ref);
  return url ? new URL(url).host : ref;
}

/** What names a piece of evidence on its chip: the file's name, else the output's or file's id. */
export function evidenceName(evidence: SrsEvidence): string {
  if (evidence.kind === "url") return evidenceHost(evidence.ref);
  return evidence.name ?? `#${evidence.ref}`;
}

/** The lines of the form with something typed, as the hub takes them. */
export function evidenceBody(drafts: readonly EvidenceDraft[]): SrsEvidenceIn[] {
  return drafts.filter((draft) => draft.ref.trim()).map((draft) => ({ kind: draft.kind, ref: draft.ref.trim() }));
}

/** Whether every typed output or file id is a whole number, and every URL one the hub takes. */
export function evidenceInvalid(drafts: readonly EvidenceDraft[]): boolean {
  return drafts.some((draft) => {
    const ref = draft.ref.trim();
    if (!ref) return false;
    return draft.kind === "url" ? evidenceUrl(ref) === null : !/^\d+$/.test(ref);
  });
}

/** The criteria still to settle: a failed or unchecked one. */
export function openCriteria<T extends { state: CriterionState }>(criteria: readonly T[]): T[] {
  return criteria.filter((criterion) => criterion.state === "failed" || criterion.state === "unchecked");
}
