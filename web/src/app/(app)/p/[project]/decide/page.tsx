import type { Route } from "next";
import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";

import { NotFoundState } from "@/components/states/states";
import { decideHref } from "@/lib/loop-queries";
import { PROJECT_NAME } from "@/lib/queries";

type Props = { params: Promise<{ project: string }> };

export default async function ProjectDecidePage({ params }: Props) {
  const project = decodeURIComponent((await params).project);
  if (!PROJECT_NAME.test(project)) {
    const t = await getTranslations("states");
    return <NotFoundState title={t("projectNotFoundTitle", { name: project })} description={t("projectNotFoundDescription")} />;
  }
  redirect(decideHref(project) satisfies Route);
}
