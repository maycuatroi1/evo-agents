import type { SrsFinding, SrsReviewRun } from "./api";

type RunState = SrsReviewRun["state"];
export type FindingLevel = SrsFinding["level"];
export type FindingKind = SrsFinding["kind"];
export type FindingStatus = SrsFinding["status"];

export const REVIEW_REFRESH_MS = 5_000;

const HOLDING: ReadonlySet<RunState> = new Set<RunState>(["queued", "leased", "running", "interactive", "verifying", "waiting", "review", "parked"]);
const BROKEN: ReadonlySet<RunState> = new Set<RunState>(["failed", "lost", "cancelled"]);

export function reviewHolds(run: SrsReviewRun | null | undefined): run is SrsReviewRun {
  return run != null && HOLDING.has(run.state);
}

export function reviewBroke(run: SrsReviewRun | null | undefined): run is SrsReviewRun {
  return run != null && BROKEN.has(run.state);
}

export function isDeciding(finding: Pick<SrsFinding, "status" | "level">): boolean {
  return finding.status === "open" && finding.level === "decide";
}

export const FINDING_LEVEL_ORDER: Record<FindingLevel, number> = { decide: 0, advisory: 1, info: 2 };

export type FindingGroups = { decide: SrsFinding[]; open: SrsFinding[]; settled: SrsFinding[] };

export function groupFindings(findings: readonly SrsFinding[]): FindingGroups {
  const open = findings.filter((finding) => finding.status === "open");
  const settled = findings.filter((finding) => finding.status !== "open");
  const byId = (a: SrsFinding, b: SrsFinding) => a.id - b.id;
  const settledAt = (finding: SrsFinding) => (finding.settled_at ? Date.parse(finding.settled_at) : 0);
  return {
    decide: open.filter(isDeciding).sort(byId),
    open: open.filter((finding) => !isDeciding(finding)).sort((a, b) => FINDING_LEVEL_ORDER[a.level] - FINDING_LEVEL_ORDER[b.level] || byId(a, b)),
    settled: [...settled].sort((a, b) => settledAt(b) - settledAt(a) || b.id - a.id),
  };
}

export type Settler = { by: "member"; login: string } | { by: "graph" } | { by: "agent" };

export function settlerOf(finding: Pick<SrsFinding, "status" | "settled_by">): Settler | null {
  if (finding.status === "open") return null;
  if (finding.settled_by) return { by: "member", login: finding.settled_by };
  return finding.status === "resolved" ? { by: "graph" } : { by: "agent" };
}

export type ApproveLock = { kind: "findings"; count: number; chat: string | null } | { kind: "review"; run: SrsReviewRun };

export function approveLock(findings: readonly SrsFinding[] | undefined, run: SrsReviewRun | null): ApproveLock | null {
  const deciding = (findings ?? []).filter(isDeciding).sort((a, b) => a.id - b.id);
  if (deciding.length > 0) {
    const chat = deciding.map((finding) => finding.chat_link).find((link) => chatTarget(link) !== null) ?? null;
    return { kind: "findings", count: deciding.length, chat };
  }
  return reviewHolds(run) ? { kind: "review", run } : null;
}

export type ChatTarget = { href: string; external: boolean };

export function chatTarget(link: string | null | undefined): ChatTarget | null {
  if (!link) return null;
  if (/^\/(?![/\\])\S*$/.test(link)) return { href: link, external: false };
  if (/^https?:\/\/\S+$/i.test(link)) return { href: link, external: true };
  return null;
}

export type DocumentFindings<D> = { document: D; findings: readonly SrsFinding[] | undefined };

export function documentsByConflicts<D extends { title: string }>(rows: readonly DocumentFindings<D>[]): DocumentFindings<D>[] {
  const weight = (row: DocumentFindings<D>) => {
    if (row.findings === undefined) return [3, 0];
    const groups = groupFindings(row.findings);
    if (groups.decide.length > 0) return [0, -groups.decide.length];
    if (groups.open.length > 0) return [1, -groups.open.length];
    return [2, 0];
  };
  return rows
    .filter((row) => row.findings === undefined || row.findings.length > 0)
    .map((row) => ({ row, key: weight(row) }))
    .sort((a, b) => a.key[0] - b.key[0] || a.key[1] - b.key[1] || a.row.document.title.localeCompare(b.row.document.title))
    .map(({ row }) => row);
}
