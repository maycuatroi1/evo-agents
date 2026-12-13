import type { Route } from "next";

export function projectSettingsHref(project: string): Route {
  return `/p/${encodeURIComponent(project)}/settings` as Route;
}
