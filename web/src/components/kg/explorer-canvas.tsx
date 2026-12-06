"use client";

import dynamic from "next/dynamic";

import { Skeleton } from "@/components/ui/skeleton";

import type { ExplorerCanvasProps } from "./explorer-canvas-view";

export const ExplorerCanvas = dynamic<ExplorerCanvasProps>(() => import("./explorer-canvas-view"), {
  ssr: false,
  loading: () => <Skeleton className="absolute inset-0 rounded-none opacity-60" />,
});
