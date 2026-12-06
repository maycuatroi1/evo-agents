"use client";

import dynamic from "next/dynamic";

export const RunTerminalPanel = dynamic(() => import("./run-terminal").then((module) => module.RunTerminalPanel), { ssr: false });
