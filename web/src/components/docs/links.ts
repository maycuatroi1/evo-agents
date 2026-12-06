import type { Route } from "next";

import { pluginPageHref, projectPluginHref } from "@/lib/plugin-queries";

import { PLUGIN } from "./api";

export function documentsHref(project: string): Route {
  return pluginPageHref(project, PLUGIN, "documents");
}

export function newDocumentHref(project: string): Route {
  return pluginPageHref(project, PLUGIN, "new");
}

export function settingsHref(project: string): Route {
  return projectPluginHref(project, PLUGIN);
}

function documentBase(project: string, slug: string): string {
  return `${documentsHref(project)}/${encodeURIComponent(slug)}`;
}

export function documentHref(project: string, slug: string, v?: number | null): Route {
  return `${documentBase(project, slug)}${v ? `?v=${v}` : ""}` as Route;
}

export function historyHref(project: string, slug: string): Route {
  return `${documentBase(project, slug)}/history` as Route;
}

export function editHref(project: string, slug: string): Route {
  return `${documentBase(project, slug)}/edit` as Route;
}
