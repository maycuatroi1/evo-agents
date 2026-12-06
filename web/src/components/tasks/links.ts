import type { Route } from "next";

import { projectHref } from "@/components/shell/nav";
import { newTaskHref, taskHref, TASKS_BOARD } from "@/lib/core-plugin-links";
import { pluginPageHref, projectPluginHref } from "@/lib/plugin-queries";

import { PLUGIN } from "./api";
import type { BoardAsk } from "./model";

export { newTaskHref, taskHref };

export function boardHref(project: string, of: BoardAsk = null): Route {
  const base = pluginPageHref(project, PLUGIN, TASKS_BOARD);
  if (of && "sprint" in of) return `${base}?${new URLSearchParams({ sprint: of.sprint }).toString()}` as Route;
  if (of) return `${base}?backlog=1` as Route;
  return base;
}

export function backlogHref(project: string): Route {
  return pluginPageHref(project, PLUGIN, "backlog");
}

export function mineHref(project: string): Route {
  return pluginPageHref(project, PLUGIN, "mine");
}

export function importHref(project: string): Route {
  return pluginPageHref(project, PLUGIN, "import");
}

export function settingsHref(project: string): Route {
  return projectPluginHref(project, PLUGIN);
}

export function planStepHref(project: string, plan: string, step: string): Route {
  return projectHref(project, `plans/${encodeURIComponent(plan)}/steps/${encodeURIComponent(step)}`);
}

export function runHref(project: string, id: number): Route {
  return projectHref(project, `runs/${id}`);
}

export function decisionHref(id: number): Route {
  return `/inbox?decision=${id}` as Route;
}
