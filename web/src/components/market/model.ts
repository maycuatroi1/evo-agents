import type { MarketPlugin } from "./queries";

export type MarketFilters = { q: string; industry: string | null; category: string | null };

export const NO_FILTERS: MarketFilters = { q: "", industry: null, category: null };

const MAX_QUERY = 200;
const MAX_FACET = 64;

function facet(value: string | null): string | null {
  const trimmed = (value ?? "").trim();
  return trimmed && trimmed.length <= MAX_FACET ? trimmed : null;
}

export function parseFilters(params: { get: (name: string) => string | null }): MarketFilters {
  return {
    q: (params.get("q") ?? "").trim().slice(0, MAX_QUERY),
    industry: facet(params.get("industry")),
    category: facet(params.get("category")),
  };
}

export function filtersSearch(filters: MarketFilters, first: Record<string, string> = {}): string {
  const params = new URLSearchParams(first);
  if (filters.q) params.set("q", filters.q);
  if (filters.industry) params.set("industry", filters.industry);
  if (filters.category) params.set("category", filters.category);
  const text = params.toString();
  return text ? `?${text}` : "";
}

export function activeFilters(filters: MarketFilters): number {
  return (filters.q ? 1 : 0) + (filters.industry ? 1 : 0) + (filters.category ? 1 : 0);
}

export function matchesQuery(plugin: MarketPlugin, q: string): boolean {
  const words = q.toLocaleLowerCase().split(/\s+/).filter(Boolean);
  const haystack = [plugin.id, plugin.name, plugin.description, plugin.publisher.id, plugin.publisher.name ?? ""]
    .join(" ")
    .toLocaleLowerCase();
  return words.every((word) => haystack.includes(word));
}

export function filterPlugins(plugins: readonly MarketPlugin[], filters: MarketFilters): MarketPlugin[] {
  return plugins.filter(
    (plugin) =>
      (!filters.industry || plugin.industries.includes(filters.industry)) &&
      (!filters.category || plugin.categories.includes(filters.category)) &&
      (!filters.q || matchesQuery(plugin, filters.q)),
  );
}

export function storeAction(plugin: Pick<MarketPlugin, "status" | "tier" | "price">): "install" | "upgrade" | null {
  if (plugin.tier !== "isolated" || plugin.price.kind !== "free") return null;
  if (plugin.status === "not_installed") return "install";
  if (plugin.status === "upgrade") return "upgrade";
  return null;
}

export function requestableProjects(grants: readonly { project: string; role: string }[]): string[] {
  return [...new Set(grants.filter((grant) => grant.role === "admin").map((grant) => grant.project))].sort();
}

export function isUntrusted(message: string | null | undefined): boolean {
  return /untrusted publisher/i.test(message ?? "");
}

export const REPO_PATTERN = /^[A-Za-z0-9_.-]{1,100}\/[A-Za-z0-9_.-]{1,100}$/;

export function repoOf(text: string): string {
  const trimmed = text.trim();
  const found = /^(?:https?:\/\/)?github\.com\/([^/\s]+\/[^/\s#?]+)/i.exec(trimmed);
  return (found ? found[1] : trimmed).replace(/\.git$/, "");
}

export const MAX_MONTHS = 36;

export function buyAction(plugin: Pick<MarketPlugin, "status" | "tier" | "price">): "buy" | "renew" | null {
  if (plugin.tier !== "isolated" || plugin.price.kind === "free") return null;
  if (plugin.status === "needs_license") return "buy";
  if (plugin.status === "installed" || plugin.status === "upgrade") return "renew";
  return null;
}

export function parseMonths(text: string): number | null {
  if (!/^\d{1,2}$/.test(text.trim())) return null;
  const months = Number(text.trim());
  return months >= 1 && months <= MAX_MONTHS ? months : null;
}

export function orderTotal(usdPerMonth: number | null | undefined, months: number | null): number | null {
  if (usdPerMonth === null || usdPerMonth === undefined || months === null) return null;
  return Math.round(usdPerMonth * 100 * months) / 100;
}

export function isEmail(email: string): boolean {
  return /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email.trim());
}

export function monthOf(now: Date): string {
  return `${now.getUTCFullYear()}-${String(now.getUTCMonth() + 1).padStart(2, "0")}`;
}

export function previousMonth(month: string): string {
  const [year, number] = month.split("-").map(Number);
  return number === 1 ? `${year - 1}-12` : `${year}-${String(number - 1).padStart(2, "0")}`;
}

export function monthOver(month: string, now: Date): boolean {
  return month < monthOf(now);
}

export function mayPayOut(line: { publisher_usd: number; paid_out?: unknown }, month: string, now: Date): boolean {
  return !line.paid_out && line.publisher_usd > 0 && monthOver(month, now);
}

export type LicenseTone = "success" | "attention" | "danger" | "neutral";

export function licenseTone(state: string | null | undefined): LicenseTone {
  if (state === "active") return "success";
  if (state === "grace") return "attention";
  if (state === "lapsed" || state === "cancelled") return "danger";
  return "neutral";
}
