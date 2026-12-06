import type { Route } from "next";

import { pluginPageHref, projectPluginHref } from "@/lib/plugin-queries";

import { PLUGIN } from "./api";

function query(params: Record<string, string | number | boolean | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [name, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== false) search.set(name, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export function documentsHref(project: string): Route {
  return pluginPageHref(project, PLUGIN, "documents");
}

export function reviewsHref(project: string): Route {
  return pluginPageHref(project, PLUGIN, "reviews");
}

export function conflictsHref(project: string): Route {
  return pluginPageHref(project, PLUGIN, "conflicts");
}

export function importHref(project: string, document?: string | null): Route {
  return `${pluginPageHref(project, PLUGIN, "import")}${query({ doc: document })}` as Route;
}

export function settingsHref(project: string): Route {
  return projectPluginHref(project, PLUGIN);
}

function documentBase(project: string, slug: string): string {
  return `${documentsHref(project)}/${encodeURIComponent(slug)}`;
}

export function documentHref(
  project: string,
  slug: string,
  at: { v?: number | null; s?: string | null; edit?: boolean } = {},
): Route {
  return `${documentBase(project, slug)}${query({ v: at.v, s: at.s, edit: at.edit ? 1 : null })}` as Route;
}

export function itemHref(project: string, slug: string, ref: string, version?: number | null): Route {
  return `${documentBase(project, slug)}/items/${encodeURIComponent(ref)}${query({ v: version })}` as Route;
}

export function versionsHref(project: string, slug: string): Route {
  return `${documentBase(project, slug)}/versions` as Route;
}

export function reviewHref(project: string, slug: string, number: number): Route {
  return `${documentBase(project, slug)}/versions/${number}` as Route;
}

export function caseAnchor(key: string): string {
  return `case-${key}`;
}

export function caseHref(project: string, slug: string, number: number, key: string): Route {
  return `${reviewHref(project, slug, number)}/cases/${encodeURIComponent(key)}` as Route;
}

export function compareHref(project: string, slug: string, from: number, to: number): Route {
  return `${documentBase(project, slug)}/compare${query({ from, to })}` as Route;
}

export function commentsHref(project: string, slug: string): Route {
  return `${documentBase(project, slug)}/comments` as Route;
}
