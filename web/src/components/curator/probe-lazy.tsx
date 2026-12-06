"use client";

import dynamic from "next/dynamic";

export const ProbeReport = dynamic(() => import("./probe-report").then((module) => module.ProbeReport), { ssr: false });
export const ProbeCard = dynamic(() => import("./probe-card").then((module) => module.ProbeCard), { ssr: false });
export const FixOfNote = dynamic(() => import("./probe-card").then((module) => module.FixOfNote), { ssr: false });
