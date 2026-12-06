import type { ReactNode } from "react";

import { requirePlugin } from "@/lib/plugins-server";

type Props = { children: ReactNode; params: Promise<{ project: string }> };

export default async function SrsLayout({ children, params }: Props) {
  await requirePlugin("srs", decodeURIComponent((await params).project), "documents");
  return children;
}
