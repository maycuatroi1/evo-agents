import "server-only";

import { notFound } from "next/navigation";

import { PROJECT_NAME } from "@/lib/queries";

const REF = /^(?:[A-Z][A-Z0-9]{0,9}-)?\d{1,9}$/;

export async function projectParam(params: Promise<{ project: string }>): Promise<string> {
  const project = decodeURIComponent((await params).project);
  if (!PROJECT_NAME.test(project)) notFound();
  return project;
}

export async function taskParams(params: Promise<{ project: string; ref: string }>): Promise<{ project: string; ref: string }> {
  const project = await projectParam(params);
  const ref = decodeURIComponent((await params).ref);
  if (!REF.test(ref)) notFound();
  return { project, ref };
}

export function searchText(value: string | string[] | undefined, max = 100): string | null {
  const found = Array.isArray(value) ? value[0] : value;
  return found ? found.slice(0, max) : null;
}

export function pageTitle(plugin: { pages: { name: string; title: string }[] } | null, page: string, fallback: string): string {
  return plugin?.pages.find((item) => item.name === page)?.title ?? fallback;
}
