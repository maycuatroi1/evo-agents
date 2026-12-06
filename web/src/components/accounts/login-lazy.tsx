"use client";

import dynamic from "next/dynamic";

const loadLogin = () => import("./login-dialog");
export const LazyLoginDialog = dynamic(() => loadLogin().then((module) => module.LoginDialog), { ssr: false });
export const preloadLogin = () => void loadLogin();
