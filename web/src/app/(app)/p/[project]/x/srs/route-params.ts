import "server-only";

import { notFound } from "next/navigation";

import { PROJECT_NAME } from "@/lib/queries";

const SLUG = /^[a-z0-9][a-z0-9-]{0,99}$/;

export async function documentParams(params: Promise<{ project: string; slug: string }>) {
  const { project, slug } = await params;
  const names = { project: decodeURIComponent(project), slug: decodeURIComponent(slug) };
  if (!PROJECT_NAME.test(names.project) || !SLUG.test(names.slug)) notFound();
  return names;
}

export function pageTitle(plugin: { pages: { name: string; title: string }[] } | null, page: string, fallback: string): string {
  return plugin?.pages.find((item) => item.name === page)?.title ?? fallback;
}
