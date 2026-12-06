import type { ReactNode } from "react";

import { requireFeature } from "@/lib/hub-settings-server";

type Props = { children: ReactNode; params: Promise<{ project: string }> };

export default async function KgFeatureLayout({ children, params }: Props) {
  await requireFeature("kg", decodeURIComponent((await params).project));
  return children;
}
