"use client";

import dynamic from "next/dynamic";

import { TableSkeleton } from "@/components/states/states";

export const LazyAccountPoolsGroup = dynamic(() => import("./account-pools-group").then((module) => module.AccountPoolsGroup), {
  ssr: false,
  loading: () => <TableSkeleton rows={2} />,
});
