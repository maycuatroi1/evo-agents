"use client";

import dynamic from "next/dynamic";

import { TableSkeleton } from "@/components/states/states";

// The tabs after Overview load when first opened: the page's first load carries the overview only.
const loading = () => <TableSkeleton rows={3} />;

export const LazyModelAccessTab = dynamic(() => import("./model-access-tab").then((module) => module.ModelAccessTab), { ssr: false, loading });
export const LazyPools = dynamic(() => import("./account-tabs").then((module) => module.PoolsTab), { ssr: false, loading });
export const LazyAccountSharing = dynamic(() => import("./account-sharing").then((module) => module.AccountSharing), { ssr: false, loading });
