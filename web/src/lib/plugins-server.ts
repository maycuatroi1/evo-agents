import "server-only";

import { notFound } from "next/navigation";

import { isApiError } from "@/lib/api/errors";
import { getQueryClient } from "@/lib/api/prefetch";
import { serverApi } from "@/lib/api/server";
import { shownPage } from "@/lib/plugin-pages";
import { type ProjectPlugin, projectPluginQuery } from "@/lib/plugin-queries";

export async function requirePlugin(plugin: string, project: string, page: string): Promise<ProjectPlugin | null> {
  let found: ProjectPlugin;
  try {
    const api = await serverApi();
    found = await getQueryClient().fetchQuery(projectPluginQuery(() => api, project, plugin));
  } catch (error) {
    if (isApiError(error) && error.kind === "not_found") notFound();
    return null;
  }
  if (shownPage(found, page) === null) notFound();
  return found;
}
