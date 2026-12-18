import type { Route } from "next";

export const credentialHref = (name: string) => `/credentials/${encodeURIComponent(name)}` as Route;
