import type { ReactNode } from "react";

import { requireFeature } from "@/lib/hub-settings-server";

type Props = { children: ReactNode; params: Promise<{ project: string }> };

export default async function CuratorFeatureLayout({ children, params }: Props) {
  await requireFeature("curator", decodeURIComponent((await params).project));
  return children;
}
