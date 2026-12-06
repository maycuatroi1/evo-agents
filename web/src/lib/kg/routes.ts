import type { Route } from "next";

import { projectHref } from "@/components/shell/nav";

import type { Scope } from "./explorer";
import type { Hops, ReviewRule } from "./types";

export const KG_SEGMENT = "kg";

export function kgHref(project: string, search?: { q?: string; kind?: string }): Route {
  const params = new URLSearchParams();
  if (search?.q) params.set("q", search.q);
  if (search?.kind) params.set("kind", search.kind);
  const query = params.toString();
  return `${projectHref(project, KG_SEGMENT)}${query ? `?${query}` : ""}` as Route;
}

export function explorerHref(project: string, scope: Scope): Route {
  const base = projectHref(project, KG_SEGMENT);
  if (scope.kind === "overview") return base;
  return `${base}?${new URLSearchParams({ [scope.kind]: scope.id }).toString()}` as Route;
}

export function buildsHref(project: string, failed = false): Route {
  const base = `${projectHref(project, KG_SEGMENT)}/builds`;
  return (failed ? `${base}?builds=failed#${BUILD_HISTORY_ANCHOR}` : base) as Route;
}

export function uploadHref(project: string): Route {
  return `${projectHref(project, KG_SEGMENT)}/upload` as Route;
}

export function answersHref(project: string, id: number): Route {
  return `${projectHref(project, KG_SEGMENT)}/answers/${id}` as Route;
}

export const NEW_PROJECT_HREF = "/projects/new" as Route;

export function initRunHref(project: string, id: number): Route {
  return projectHref(project, `runs/${id}`);
}

const BUILD_HISTORY_ANCHOR = "build-history";

export function nodeHref(project: string, id: string, hops?: Hops): Route {
  const params = new URLSearchParams({ id });
  if (hops !== undefined && hops !== 2) params.set("hops", String(hops));
  return `${projectHref(project, KG_SEGMENT)}/node?${params.toString()}` as Route;
}

export function clusterHref(project: string, id: string): Route {
  return `${projectHref(project, KG_SEGMENT)}/cluster?${new URLSearchParams({ id }).toString()}` as Route;
}

export type ReviewState = "open" | "dismissed" | "all";
export type ReviewFilter = { rule?: ReviewRule | null; cluster?: string | null; state?: ReviewState };

export function reviewHref(project: string, filter: ReviewFilter = {}): Route {
  const params = new URLSearchParams();
  if (filter.rule) params.set("rule", filter.rule);
  if (filter.cluster) params.set("cluster", filter.cluster);
  if (filter.state && filter.state !== "open") params.set("state", filter.state);
  const query = params.toString();
  return `${projectHref(project, KG_SEGMENT)}/review${query ? `?${query}` : ""}` as Route;
}
