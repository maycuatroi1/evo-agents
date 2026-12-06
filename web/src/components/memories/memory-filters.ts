import { HANDLE } from "@/lib/agent-rules";

import { isMemoryType, type MemoryType } from "./memory-meta";

export type MemoryFilters = { q: string; location: string | null; type: MemoryType | null; agent: string | null };

export const NO_FILTERS: MemoryFilters = { q: "", location: null, type: null, agent: null };

export const MAX_QUERY = 500; // the API's bound on q

type Params = { get(name: string): string | null };

export function readFilters(params: Params): MemoryFilters {
  const q = (params.get("q") ?? "").trim().slice(0, MAX_QUERY);
  const location = params.get("location")?.trim() || null;
  const type = params.get("type");
  const agent = params.get("agent")?.trim().replace(/^@/, "").toLowerCase() || null;
  return {
    q,
    location: location && location.length <= 255 ? location : null,
    type: type && isMemoryType(type) ? type : null,
    agent: agent && HANDLE.test(agent) ? agent : null,
  };
}

export type SearchRecord = Record<string, string | string[] | undefined>;

export function recordParams(record: SearchRecord): Params {
  return {
    get: (name) => {
      const value = record[name];
      return typeof value === "string" ? value : Array.isArray(value) ? (value[0] ?? null) : null;
    },
  };
}

export function filtersQuery(filters: MemoryFilters): string {
  const params = new URLSearchParams();
  if (filters.q.trim()) params.set("q", filters.q.trim());
  if (filters.location) params.set("location", filters.location);
  if (filters.type) params.set("type", filters.type);
  if (filters.agent) params.set("agent", filters.agent);
  const text = params.toString();
  return text ? `?${text}` : "";
}

export function isFiltered(filters: MemoryFilters): boolean {
  return Boolean(filters.q || filters.location || filters.type || filters.agent);
}

type Faceted = { location: string; type: string };

export function countBy<T>(items: readonly T[], key: (item: T) => string): Map<string, number> {
  const counts = new Map<string, number>();
  for (const item of items) counts.set(key(item), (counts.get(key(item)) ?? 0) + 1);
  return counts;
}

export function applyFilters<T extends Faceted>(items: readonly T[], filters: MemoryFilters): T[] {
  return items.filter(
    (item) => (!filters.location || item.location === filters.location) && (!filters.type || item.type === filters.type),
  );
}

export function locationOptions(declared: readonly string[], items: readonly Faceted[]): string[] {
  const seen = new Set(declared);
  const extra = [...new Set(items.map((item) => item.location))].filter((location) => !seen.has(location)).sort();
  return [...declared, ...extra];
}
