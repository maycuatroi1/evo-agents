import { HELD_STATES, MAX_QUERY, type RunKind, type RunQuery, RUNS_PAGE, RUN_STATES, type RunState, type StateCounts } from "./queries";

export const RUN_FACETS = ["running", "active", "idle", "review", "done", "ended"] as const;
export type RunFacet = (typeof RUN_FACETS)[number];

export const FACET_STATES: Record<RunFacet, readonly RunState[]> = {
  running: HELD_STATES,
  active: ["queued", ...HELD_STATES, "parked"],
  idle: ["idle"],
  review: ["review"],
  done: ["done"],
  ended: ["failed", "lost", "cancelled", "ended"],
};

export const DEFAULT_FACET: RunFacet = "running";

export function defaultFacet(counts: StateCounts): RunFacet | null {
  return facetCount(counts, DEFAULT_FACET) > 0 ? DEFAULT_FACET : null;
}

export const ALL_STATES: readonly RunState[] = RUN_STATES.filter((state) => state !== "idle");

export function isRunFacet(value: string | null | undefined): value is RunFacet {
  return (RUN_FACETS as readonly string[]).includes(value ?? "");
}

export const KIND_FILTERS = ["local", "judge"] as const satisfies readonly RunKind[];
export type KindFilter = (typeof KIND_FILTERS)[number];

export function isKindFilter(value: string | null | undefined): value is KindFilter {
  return (KIND_FILTERS as readonly string[]).includes(value ?? "");
}

export type RunFilters = {
  facet: RunFacet | null;
  kind: KindFilter | null;
  account: string;
  q: string;
  page: number;
};

export const NO_FILTERS: RunFilters = { facet: null, kind: null, account: "", q: "", page: 1 };
export const MAX_PAGE = Math.floor(100_000 / RUNS_PAGE) + 1;

type Params = { get(name: string): string | null };

export function readFilters(source: Params, fallback: RunFacet | null = DEFAULT_FACET): RunFilters {
  const facet = source.get("state");
  const kind = source.get("kind");
  const page = Number(source.get("page") ?? "1");
  return {
    facet: isRunFacet(facet) ? facet : facet === "all" ? null : fallback,
    kind: isKindFilter(kind) ? kind : null,
    account: (source.get("account") ?? "").trim().slice(0, MAX_QUERY),
    q: (source.get("q") ?? "").trim().slice(0, MAX_QUERY),
    page: Number.isInteger(page) && page >= 1 && page <= MAX_PAGE ? page : 1,
  };
}

export function filtersSearch(filters: RunFilters, fallback: RunFacet | null = DEFAULT_FACET): string {
  const params = new URLSearchParams();
  if (filters.facet !== fallback) params.set("state", filters.facet ?? "all");
  if (filters.kind) params.set("kind", filters.kind);
  if (filters.account) params.set("account", filters.account);
  if (filters.q) params.set("q", filters.q);
  if (filters.page > 1) params.set("page", String(filters.page));
  const text = params.toString();
  return text ? `?${text}` : "";
}

export function isFiltered(filters: RunFilters, fallback: RunFacet | null = DEFAULT_FACET): boolean {
  return filters.facet !== fallback || filters.kind !== null || filters.account !== "" || filters.q !== "";
}

export function listQuery(filters: RunFilters): RunQuery {
  return {
    group: "session",
    states: filters.facet ? FACET_STATES[filters.facet] : ALL_STATES,
    kind: filters.kind,
    account: filters.account,
    q: filters.q,
    limit: RUNS_PAGE,
    offset: (filters.page - 1) * RUNS_PAGE,
  };
}

export function facetCount(counts: StateCounts, facet: RunFacet | null): number {
  const states = facet ? FACET_STATES[facet] : ALL_STATES;
  return states.reduce((sum, state) => sum + (counts[state] ?? 0), 0);
}
