import type { SrsUseCase, SrsUseCaseReview } from "./api";
import type { ReviewBlock } from "./model";

export type CaseSummary = { total: number; approved: number; pending: number; asked: number };

export function summarize(cases: readonly SrsUseCase[]): CaseSummary {
  const count = (state: SrsUseCase["state"]) => cases.filter((one) => one.state === state).length;
  return { total: cases.length, approved: count("approved") + count("superseded"), pending: count("pending"), asked: count("changes_requested") };
}

export function caseDone(useCase: Pick<SrsUseCase, "state">): boolean {
  return useCase.state === "approved" || useCase.state === "superseded";
}

export function wroteCase(useCase: Pick<SrsUseCase, "authors">, login: string | null): boolean {
  return login !== null && (useCase.authors ?? []).includes(login);
}

export function holdsVersion(cases: readonly SrsUseCase[]): boolean {
  return cases.some((one) => one.state === "changes_requested");
}

export function caseBlock(block: ReviewBlock | null): Exclude<ReviewBlock, "reviewed"> | null {
  return block === "reviewed" ? null : block;
}

export function caseName(useCase: Pick<SrsUseCase, "code" | "title"> & { rev?: number | null }): string {
  const name = useCase.code ?? useCase.title;
  return useCase.rev ? `${name} r${useCase.rev}` : name;
}

export function caseRef(useCase: Pick<SrsUseCase, "code" | "key">): string {
  return useCase.code ?? useCase.key;
}

export function ownReview(useCase: Pick<SrsUseCase, "reviews">, login: string | null): SrsUseCaseReview | null {
  return login === null ? null : (useCase.reviews.find((review) => review.reviewer === login) ?? null);
}

export function carriedFrom(review: Pick<SrsUseCaseReview, "version">, version: number): number | null {
  return review.version < version ? review.version : null;
}

export function caseVersion(useCase: Pick<SrsUseCase, "change">, version: number, approved: number | null): number | null {
  return useCase.change === "removed" ? approved : version;
}

export function caseOf(cases: readonly SrsUseCase[], item: { key: string; kind: string }): SrsUseCase | null {
  return item.kind === "use_case" ? (cases.find((one) => one.key === item.key) ?? null) : null;
}
