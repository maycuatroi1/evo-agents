import type { Route } from "next";

import { filtersSearch } from "@/components/workers/model";
import { buildsHref } from "@/lib/kg/routes";

import { type AdminOverview, type ProjectFailedBuilds, tokensHref } from "./data";
import { searchOf } from "@/lib/url-params";

export type AttentionTone = "danger" | "attention" | "neutral";

export type Attention =
  | { kind: "builds"; tone: AttentionTone; href: Route; builds: ProjectFailedBuilds; days: number }
  | { kind: "offline"; tone: "danger"; href: Route; count: number; seconds: number }
  | { kind: "expiring"; tone: "attention"; href: Route; count: number; days: number }
  | { kind: "unused"; tone: "neutral"; href: Route; count: number; days: number }
  | { kind: "notSignedIn"; tone: "neutral"; href: Route; count: number }
  | { kind: "deletions"; tone: "neutral"; href: null; count: number; bytes: number };

export function failedBuildsHref(project: string): Route {
  return buildsHref(project, true);
}

export function membersHref(project?: string): Route {
  return `/admin/members${searchOf({ project: project ?? "" })}` as Route;
}

export function offlineWorkersHref(): Route {
  return `/workers${filtersSearch({ status: "offline", q: "" })}` as Route;
}

const TONE_ORDER: Record<AttentionTone, number> = { danger: 0, attention: 1, neutral: 2 };

export function attentionItems(overview: AdminOverview): Attention[] {
  const { tokens, workers, members, storage, kg_builds: builds } = overview;
  const items: Attention[] = builds.projects.map((project) => ({
    kind: "builds",
    tone: project.latest_status === "failed" ? "danger" : "neutral",
    href: failedBuildsHref(project.project),
    builds: project,
    days: builds.days,
  }));
  if (workers.offline > 0) {
    items.push({ kind: "offline", tone: "danger", href: offlineWorkersHref(), count: workers.offline, seconds: workers.offline_after_seconds });
  }
  if (tokens.expiring > 0) {
    items.push({ kind: "expiring", tone: "attention", href: tokensHref({ state: "expiring" }), count: tokens.expiring, days: tokens.expiring_days });
  }
  if (tokens.unused > 0) {
    items.push({ kind: "unused", tone: "neutral", href: tokensHref({ state: "unused" }), count: tokens.unused, days: tokens.unused_days });
  }
  if (members.not_signed_in > 0) {
    items.push({ kind: "notSignedIn", tone: "neutral", href: membersHref(), count: members.not_signed_in });
  }
  if (storage.pending_deletions > 0) {
    items.push({ kind: "deletions", tone: "neutral", href: null, count: storage.pending_deletions, bytes: storage.pending_bytes });
  }
  // A stable sort: within a tone, the order above (builds latest failure first, as the API sends them).
  return items.sort((a, b) => TONE_ORDER[a.tone] - TONE_ORDER[b.tone]);
}

export function attentionKey(item: Attention): string {
  return item.kind === "builds" ? `builds-${item.builds.project}` : item.kind;
}

export function splitAttention(items: readonly Attention[]): { pressing: Attention[]; information: Attention[] } {
  return { pressing: items.filter((item) => item.tone !== "neutral"), information: items.filter((item) => item.tone === "neutral") };
}

export function grantTotal(grants: { admins: number; writers: number; readers: number }): number {
  return grants.admins + grants.writers + grants.readers;
}

export const TABLE_AREAS = [
  "access",
  "projects",
  "content",
  "runs",
  "credentials",
  "notifications",
  "graph",
  "storage",
  "queue",
  "other",
] as const;
export type TableArea = (typeof TABLE_AREAS)[number];

const EXACT: Record<string, TableArea> = {
  users: "access",
  tokens: "access",
  grants: "access",
  audit: "access",
  decisions: "runs",
  secrets: "credentials",
  secret_bindings: "credentials",
  credential_leases: "credentials",
};

const PREFIXES: readonly [string, TableArea][] = [
  ["project_", "projects"],
  ["projects", "projects"],
  ["memor", "content"],
  ["plan", "content"],
  ["skill", "content"],
  ["worker", "runs"],
  ["run", "runs"],
  ["notification", "notifications"],
  ["kg_", "graph"],
  ["blob", "storage"],
  ["procrastinate_", "queue"],
];

export function tableArea(table: string): TableArea {
  if (table in EXACT) return EXACT[table];
  return PREFIXES.find(([prefix]) => table.startsWith(prefix))?.[1] ?? "other";
}

export type TableRow = { table: string; area: TableArea; rows: number };

export function tableRows(stats: Record<string, number>): { rows: TableRow[]; total: number } {
  const rows = Object.entries(stats).map(([table, count]) => ({ table, area: tableArea(table), rows: count }));
  return { rows, total: rows.reduce((sum, row) => sum + row.rows, 0) };
}
