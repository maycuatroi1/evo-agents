const int = (name: string, fallback: number) => Number.parseInt(process.env[name] ?? "", 10) || fallback;

export const WEB_PORT = int("E2E_WEB_PORT", 3324);
export const API_PORT = int("E2E_API_PORT", 18324);
export const STACK_PORT = int("E2E_STACK_PORT", 18325);

export const WEB_ORIGIN = `http://localhost:${WEB_PORT}`;
export const API_URL = `http://127.0.0.1:${API_PORT}`;
export const STACK_URL = `http://127.0.0.1:${STACK_PORT}`;
export const ADMIN_LOGIN = process.env.E2E_ADMIN_LOGIN ?? "e2e-admin";

export const DEPLOYED_BASE_URL = process.env.PLAYWRIGHT_BASE_URL?.replace(/\/+$/, "") || null;
export const BASE_URL = DEPLOYED_BASE_URL ?? WEB_ORIGIN;
