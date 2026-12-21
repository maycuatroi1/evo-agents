export const SESSION_COOKIE = "evo_hub_session";

export const SESSION_TOKEN = /^evs_[A-Za-z0-9_-]{43}$/;

export const API_LOGIN_PATH = "/v1/auth/web/login";

export const LOGIN_PATH = "/login";

export const CONSENT_PATH = "/oauth/consent";

export const PRODUCT_PATH = "/about";

export const PUBLIC_PATHS: ReadonlySet<string> = new Set([LOGIN_PATH, PRODUCT_PATH]);

export const INVITE_PAGE = /^\/invite\/[^/]+$/;

export function isPublicPath(pathname: string): boolean {
  return PUBLIC_PATHS.has(pathname) || INVITE_PAGE.test(pathname);
}

export const LOCALE_COOKIE = "NEXT_LOCALE";

export function hasSession(value: string | undefined): boolean {
  return value !== undefined && SESSION_TOKEN.test(value);
}
