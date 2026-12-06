import "server-only";

import { notFound } from "next/navigation";

import { CLAIM_CODE, SLUG } from "@/components/canvas/model";
import { PROJECT_NAME } from "@/lib/queries";

export async function canvasParams(params: Promise<{ project: string; slug: string }>) {
  const { project, slug } = await params;
  const names = { project: decodeURIComponent(project), slug: decodeURIComponent(slug) };
  if (!PROJECT_NAME.test(names.project) || !SLUG.test(names.slug)) notFound();
  return names;
}

export function claimCode(ref: string): string {
  const code = decodeURIComponent(ref).toUpperCase();
  if (!CLAIM_CODE.test(code)) notFound();
  return code;
}

export function baselineNumber(value: string): number {
  if (!/^[1-9][0-9]{0,8}$/.test(value)) notFound();
  return Number(value);
}

export function pageTitle(plugin: { pages: { name: string; title: string }[] } | null, page: string, fallback: string): string {
  return plugin?.pages.find((item) => item.name === page)?.title ?? fallback;
}
