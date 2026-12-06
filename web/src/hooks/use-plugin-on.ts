"use client";

import { useQuery } from "@tanstack/react-query";

import { browserApi } from "@/lib/api/browser";
import { shownPage } from "@/lib/plugin-pages";
import { projectPluginQuery } from "@/lib/plugin-queries";

export function usePluginPageOn(project: string, plugin: string, page: string): boolean {
  const { data } = useQuery({ ...projectPluginQuery(browserApi, project, plugin), retry: false });
  return shownPage(data, page) !== null;
}
