import type { SrsQueuedUseCase, SrsQueuedVersion } from "./api";
import { reviewBroke, reviewHolds } from "./findings-model";
import { ownReview } from "./use-case-model";

export const QUEUE_REFRESH_MS = 15_000;

export const SUMMARY_CHARS = 160;
export const INTENT_CHARS = 200;

export type CardStatus =
  | { kind: "asked" }
  | { kind: "approved" }
  | { kind: "others" }
  | { kind: "changes" }
  | { kind: "ba_review" }
  | { kind: "deciding"; count: number }
  | { kind: "waiting" };

export type QueueCard = { version: SrsQueuedVersion; useCase: SrsQueuedUseCase | null; status: CardStatus };

type Version = Pick<SrsQueuedVersion, "may_review" | "held_by" | "deciding" | "reviews" | "round">;

function ownVersionReview(version: Pick<SrsQueuedVersion, "reviews" | "round">, login: string | null) {
  return login === null ? null : (version.reviews.find((review) => review.round === version.round && review.reviewer === login) ?? null);
}

function held(version: Version, deciding: number): CardStatus | null {
  if (version.held_by === "ba_review") return { kind: "ba_review" };
  if (deciding > 0) return { kind: "deciding", count: deciding };
  if (version.held_by === "findings" && version.deciding > 0) return { kind: "deciding", count: version.deciding };
  return null;
}

function caseHeld(useCase: Pick<SrsQueuedUseCase, "held_by" | "deciding">): CardStatus | null {
  if (useCase.held_by === "ba_review") return { kind: "ba_review" };
  if (useCase.held_by === "findings") return { kind: "deciding", count: Math.max(useCase.deciding, 1) };
  return null;
}

export function cardStatus(
  version: Version,
  useCase: Pick<SrsQueuedUseCase, "state" | "reviews" | "deciding" | "held_by" | "may_review"> | null,
  login: string | null,
): CardStatus {
  if (useCase === null) {
    const own = ownVersionReview(version, login);
    if (own) return { kind: own.decision === "approve" ? "approved" : "asked" };
    if (!version.may_review) return { kind: "others" };
    return held(version, 0) ?? { kind: "waiting" };
  }
  const own = ownReview(useCase, login);
  if (own?.decision === "request_changes") return { kind: "asked" };
  if (own?.decision === "approve" || useCase.state === "approved" || useCase.state === "superseded") return { kind: "approved" };
  if (!useCase.may_review) return { kind: "others" };
  if (useCase.state === "changes_requested") return { kind: "changes" };
  return caseHeld(useCase) ?? { kind: "waiting" };
}

export function waitsForViewer(status: CardStatus): boolean {
  return status.kind === "waiting" || status.kind === "deciding";
}

export function queueCards(queue: readonly SrsQueuedVersion[], login: string | null): { mine: QueueCard[]; others: QueueCard[] } {
  const mine: QueueCard[] = [];
  const others: QueueCard[] = [];
  for (const version of queue) {
    const cases = version.use_cases.length > 0 ? version.use_cases : [null];
    for (const useCase of cases) {
      const card = { version, useCase, status: cardStatus(version, useCase, login) };
      (waitsForViewer(card.status) ? mine : others).push(card);
    }
  }
  return { mine, others };
}

export function nextCard(queue: readonly SrsQueuedVersion[], login: string | null, current: { document: string; number: number; key: string | null }): QueueCard | null {
  const { mine } = queueCards(queue, login);
  const isCurrent = (card: QueueCard) =>
    card.version.document === current.document && card.version.number === current.number && (card.useCase?.key ?? null) === current.key;
  const at = mine.findIndex(isCurrent);
  const after = at < 0 ? mine : [...mine.slice(at + 1), ...mine.slice(0, at)];
  return after.find((card) => !isCurrent(card)) ?? null;
}

export type BaLine =
  | { kind: "running" }
  | { kind: "here"; count: number }
  | { kind: "elsewhere"; count: number }
  | { kind: "clear" }
  | { kind: "broke" }
  | null;

export function baLine(version: Pick<SrsQueuedVersion, "review_run" | "held_by" | "deciding">, useCase: Pick<SrsQueuedUseCase, "deciding"> | null): BaLine {
  const run = version.review_run;
  if (version.held_by === "ba_review" || reviewHolds(run)) return { kind: "running" };
  if (reviewBroke(run)) return { kind: "broke" };
  const here = useCase?.deciding ?? 0;
  if (here > 0) return { kind: "here", count: here };
  if (version.deciding > 0) return { kind: "elsewhere", count: version.deciding };
  return run ? { kind: "clear" } : null;
}

export function plainLine(text: string): string {
  return text
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/(\*\*|__|`)/g, "")
    .replace(/<br\s*\/?>/gi, " ")
    .replace(/\s+/g, " ")
    .trim();
}

export function clip(text: string, max: number): string {
  const line = plainLine(text);
  if (line.length <= max) return line;
  const cut = line.slice(0, max - 1);
  const space = cut.lastIndexOf(" ");
  return `${(space > max * 0.6 ? cut.slice(0, space) : cut).replace(/[\s,.;:]+$/, "")}…`;
}
