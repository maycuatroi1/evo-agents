"use client";

import dynamic from "next/dynamic";

import { Skeleton } from "@/components/ui/skeleton";

import type { ExplorerLayout } from "./explorer-layout";
import type { GraphCanvasProps } from "./graph-canvas-view";

export const LAYOUTS: readonly ExplorerLayout[] = ["radial", "force", "tree"];

export const GraphCanvas = dynamic<GraphCanvasProps>(() => import("./graph-canvas-view"), {
  ssr: false,
  loading: () => <Skeleton className="h-[28rem] w-full rounded-md xl:h-[32rem]" />,
});
