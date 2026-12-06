import type { ReactNode } from "react";

import { requirePlugin } from "@/lib/plugins-server";

type Props = { children: ReactNode; params: Promise<{ project: string }> };

export default async function NotesLayout({ children, params }: Props) {
  await requirePlugin("notes", decodeURIComponent((await params).project), "entries");
  return children;
}
