"use client";

import dynamic from "next/dynamic";

const loadShare = () => import("./share-dialog");
export const LazyShareDialog = dynamic(() => loadShare().then((module) => module.ShareDialog), { ssr: false });
export const preloadShare = () => void loadShare();
