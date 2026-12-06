"use client";

import dynamic from "next/dynamic";

const loadDialog = () => import("./agent-account-dialog");
export const LazyAgentAccountDialog = dynamic(() => loadDialog().then((module) => module.AgentAccountDialog), { ssr: false });
export const preloadAgentAccountDialog = () => void loadDialog();
