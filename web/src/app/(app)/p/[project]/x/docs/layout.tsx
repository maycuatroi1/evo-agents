import type { ReactNode } from "react";

import { requirePlugin } from "@/lib/plugins-server";

type Props = { children: ReactNode; params: Promise<{ project: string }> };

export default async function DocsLayout({ children, params }: Props) {
  await requirePlugin("docs", decodeURIComponent((await params).project), "documents");
  return children;
}
