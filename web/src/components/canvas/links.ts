import type { Route } from "next";

import { projectHref } from "@/components/shell/nav";
import { pluginPageHref } from "@/lib/plugin-queries";

import { PAGE, PLUGIN } from "./api";

export function canvasesHref(project: string): Route {
  return pluginPageHref(project, PLUGIN, PAGE);
}

export function canvasHref(project: string, slug: string, archived = false): Route {
  return `${canvasesHref(project)}/${encodeURIComponent(slug)}${archived ? "?archived=1" : ""}` as Route;
}

export function claimHref(project: string, slug: string, code: string): Route {
  return `${canvasHref(project, slug)}/claims/${encodeURIComponent(code)}` as Route;
}

export function baselineHref(project: string, slug: string, number: number): Route {
  return `${canvasHref(project, slug)}/baselines/${number}` as Route;
}

export function settingsHref(project: string): Route {
  return `/p/${encodeURIComponent(project)}/plugins/${PLUGIN}` as Route;
}

export function runHref(project: string, id: number): Route {
  return projectHref(project, `runs/${id}`);
}
