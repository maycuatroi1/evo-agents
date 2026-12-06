import type { CriterionState, EvidenceKind, SrsEvidence, SrsEvidenceIn } from "./acceptance-api";

export const EVIDENCE_KINDS = ["url", "output", "file"] as const satisfies readonly EvidenceKind[];
export const MAX_EVIDENCE = 20; // evo_agents.hub.tables.areas.srs.MAX_EVIDENCE
export const MAX_ENVIRONMENT_CHARS = 200; // MAX_ENVIRONMENT_CHARS of the same file
export const MAX_REF_CHARS = 2_000; // MAX_EVIDENCE_REF_CHARS
export const MAX_NOTE_CHARS = 10_000; // MAX_REVIEW_CHARS

export type EvidenceDraft = { id: number; kind: EvidenceKind; ref: string };

export const STATE_ORDER: Record<CriterionState, number> = { failed: 0, unchecked: 1, passed: 2, waived: 3 };

export function evidenceUrl(ref: string): string | null {
  try {
    const url = new URL(ref);
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch {
    return null;
  }
}

export function evidenceHost(ref: string): string {
  const url = evidenceUrl(ref);
  return url ? new URL(url).host : ref;
}

export function evidenceName(evidence: SrsEvidence): string {
  if (evidence.kind === "url") return evidenceHost(evidence.ref);
  return evidence.name ?? `#${evidence.ref}`;
}

export function evidenceBody(drafts: readonly EvidenceDraft[]): SrsEvidenceIn[] {
  return drafts.filter((draft) => draft.ref.trim()).map((draft) => ({ kind: draft.kind, ref: draft.ref.trim() }));
}

export function evidenceInvalid(drafts: readonly EvidenceDraft[]): boolean {
  return drafts.some((draft) => {
    const ref = draft.ref.trim();
    if (!ref) return false;
    return draft.kind === "url" ? evidenceUrl(ref) === null : !/^\d+$/.test(ref);
  });
}

export function openCriteria<T extends { state: CriterionState }>(criteria: readonly T[]): T[] {
  return criteria.filter((criterion) => criterion.state === "failed" || criterion.state === "unchecked");
}
