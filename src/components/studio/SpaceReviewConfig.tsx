"use client";

import { useCallback, useEffect, useState } from "react";
import type { Level } from "@/lib/review/config";
import { api } from "../create/api";
import { ReviewConfigEditor } from "../thread/ReviewConfigEditor";

// The sign-off chain and the gates the space's campaigns get unless one sets its own: the space admin's (the Creative
// Director and the CMO) to change.

type Source = "campaign" | "space" | "default";
interface View {
  config: { chain: Level[]; gates: string[]; source: { chain: Source; gates: Source } };
  role: string;
}

const ADMIN = new Set(["creative_director", "cmo"]);

export function SpaceReviewConfig({ slug }: { slug: string }) {
  const [view, setView] = useState<View | null>(null);
  const load = useCallback(async () => {
    setView(await api<View>(`/api/spaces/${slug}/review-config`).catch(() => null));
  }, [slug]);
  useEffect(() => {
    void load();
  }, [load]);
  if (!view || !ADMIN.has(view.role)) return null;
  return <ReviewConfigEditor key={slug} url={`/api/spaces/${slug}/review-config`} config={view.config} onSaved={load} scope="space" />;
}
