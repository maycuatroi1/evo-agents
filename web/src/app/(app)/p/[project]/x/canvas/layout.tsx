import type { ReactNode } from "react";

import { requirePlugin } from "@/lib/plugins-server";

type Props = { children: ReactNode; params: Promise<{ project: string }> };

export default async function CanvasLayout({ children, params }: Props) {
  await requirePlugin("canvas", decodeURIComponent((await params).project), "canvases");
  return children;
}
