"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { browserApi } from "@/lib/api/browser";
import { whoamiQuery } from "@/lib/queries";

import { HELD_STATES, type Run } from "./queries";
import type { RunViewer } from "./run-model";

export type LiveTab = { open: boolean; sessionCreatedAt: string | null };

export function browserAccess(
  run: Pick<Run, "dispatched_by" | "browser" | "kind" | "state" | "worker_id">,
  viewer: Pick<RunViewer, "login"> | null,
): { open: boolean } | null {
  if (!viewer || viewer.login !== run.dispatched_by || !run.browser || run.kind === "local") return null;
  return { open: (HELD_STATES as readonly string[]).includes(run.state) && run.worker_id !== null };
}

export function useLiveTab(access: { open: boolean } | null): LiveTab | null {
  const { data: me } = useQuery(whoamiQuery(browserApi));
  const [offered, setOffered] = useState(false);
  if (access?.open && !offered) setOffered(true);
  if (access === null || !(access.open || offered)) return null;
  return { open: access.open, sessionCreatedAt: me?.token.kind === "web" ? me.token.created_at : null };
}
