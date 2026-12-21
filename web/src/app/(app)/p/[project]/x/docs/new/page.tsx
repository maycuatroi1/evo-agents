import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { fromRecord } from "@/lib/url-params";
import { NewDocumentPage } from "@/components/docs/edit-page";
import { parseDocsView } from "@/components/docs/model";

import { projectParam } from "../route-params";

type Props = {
  params: Promise<{ project: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const t = await getTranslations("docs.meta");
  return { title: t("new", { project: decodeURIComponent((await params).project) }) };
}

export default async function DocsNewRoute({ params, searchParams }: Props) {
  const { folder } = parseDocsView(fromRecord(await searchParams));
  return <NewDocumentPage project={await projectParam(params)} folder={folder} />;
}
