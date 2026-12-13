import type { Route } from "next";
import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";

import { NotFoundState } from "@/components/states/states";
import { decideHref } from "@/lib/loop-queries";
import { PROJECT_NAME } from "@/lib/queries";

type Props = {
  params: Promise<{ project: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};

export default async function ProjectDecidePage({ params, searchParams }: Props) {
  const project = decodeURIComponent((await params).project);
  if (!PROJECT_NAME.test(project)) {
    const t = await getTranslations("states");
    return <NotFoundState title={t("projectNotFoundTitle", { name: project })} description={t("projectNotFoundDescription")} />;
  }
  const href = decideHref(project) satisfies Route;
  const kept = new URLSearchParams();
  for (const [name, value] of Object.entries(await searchParams)) {
    if (name !== "project" && typeof value === "string") kept.set(name, value);
  }
  redirect((kept.size ? `${href}&${kept.toString()}` : href) as Route);
}
