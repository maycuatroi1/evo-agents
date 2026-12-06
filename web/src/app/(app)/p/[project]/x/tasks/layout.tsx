import type { ReactNode } from "react";

import { TASKS_BOARD, TASKS_PLUGIN } from "@/lib/core-plugin-links";
import { requirePlugin } from "@/lib/plugins-server";

type Props = { children: ReactNode; params: Promise<{ project: string }> };

export default async function TasksLayout({ children, params }: Props) {
  await requirePlugin(TASKS_PLUGIN, decodeURIComponent((await params).project), TASKS_BOARD);
  return children;
}
