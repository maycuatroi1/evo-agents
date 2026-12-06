import type { Route } from "next";

import { pluginPageHref } from "@/lib/plugin-queries";

export const SRS_PLUGIN = "srs";
export const TASKS_PLUGIN = "tasks";
export const CANVAS_PLUGIN = "canvas";
export const TASKS_BOARD = "board";

export function taskHref(project: string, ref: string): Route {
  return `${pluginPageHref(project, TASKS_PLUGIN, TASKS_BOARD)}/${encodeURIComponent(ref)}` as Route;
}

export function newTaskHref(project: string, given: { link?: string | null; sprint?: string | null } = {}): Route {
  const search = new URLSearchParams();
  if (given.link) search.set("link", given.link);
  if (given.sprint) search.set("sprint", given.sprint);
  const query = search.toString();
  return `${pluginPageHref(project, TASKS_PLUGIN, TASKS_BOARD)}/new${query ? `?${query}` : ""}` as Route;
}

export function canvasPageHref(project: string, slug: string): Route {
  return `${pluginPageHref(project, CANVAS_PLUGIN, "canvases")}/${encodeURIComponent(slug)}` as Route;
}

export function claimPageHref(project: string, slug: string, code: string): Route {
  return `${canvasPageHref(project, slug)}/claims/${encodeURIComponent(code)}` as Route;
}

export function srsItemHref(project: string, slug: string, code: string): Route {
  return `${pluginPageHref(project, SRS_PLUGIN, "documents")}/${encodeURIComponent(slug)}/items/${encodeURIComponent(code)}` as Route;
}

export function ticketRef(nodeId: string): string | null {
  const found = /^plugin\.tasks:ticket:([A-Z][A-Z0-9]{0,9}-\d+)$/.exec(nodeId);
  return found ? found[1] : null;
}
