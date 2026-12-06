"use client";

import dynamic from "next/dynamic";

const loadDialog = () => import("./provider-dialog");
const loadKey = () => import("./provider-key-dialog");
export const LazyProviderDialog = dynamic(() => loadDialog().then((module) => module.ProviderDialog), { ssr: false });
export const LazyProviderKeyDialog = dynamic(() => loadKey().then((module) => module.ProviderKeyDialog), { ssr: false });
export const LazyProviderDeleteDialog = dynamic(() => loadKey().then((module) => module.ProviderDeleteDialog), { ssr: false });
export const preloadProvider = () => void loadDialog();

// The weekly budget of a model account, which few open.
export const LazyBudgetDialog = dynamic(() => import("./budget-dialog").then((module) => module.BudgetDialog), { ssr: false });
