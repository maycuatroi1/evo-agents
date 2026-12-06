"use client";

import dynamic from "next/dynamic";

export const RunBrowserPanel = dynamic(() => import("./run-browser").then((module) => module.RunBrowserPanel), { ssr: false });
