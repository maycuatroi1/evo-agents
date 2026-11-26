import { DEFAULT_THEME, isTheme, type Theme } from "./design/tokens";
import { DEFAULT_LOCALE, isLocale, type Locale } from "./i18n";

// Theme and language, remembered per person. The app has no per-user store of its own, so the choice lives in
// one cookie the server reads before it renders (no flash of the wrong theme or language) and in localStorage
// as a copy that restores the cookie when it is cleared. Each person signed in on the browser gets an entry
// under a hash of their login; "_" holds the choice made while signed out, the fallback for a new person.

export const PREFS_COOKIE = "ws_prefs";
export const PREFS_STORAGE = "ws:prefs";
export const PREFS_MAX_AGE = 60 * 60 * 24 * 365;
const MAX_ENTRIES = 8;
const ANON = "_";

export interface Prefs {
  theme: Theme;
  locale: Locale;
}

export const DEFAULT_PREFS: Prefs = { theme: DEFAULT_THEME, locale: DEFAULT_LOCALE };

type Entries = Record<string, { t?: string; l?: string }>;

/** A short, stable key for a login, so the cookie does not spell out who signed in on the browser. */
export function prefsKey(login: string | null | undefined): string {
  if (!login) return ANON;
  let h = 0x811c9dc5;
  for (let i = 0; i < login.length; i++) {
    h ^= login.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h.toString(36);
}

function parse(raw: string | null | undefined): Entries {
  if (!raw) return {};
  try {
    const v = JSON.parse(decodeURIComponent(raw)) as unknown;
    return v && typeof v === "object" && !Array.isArray(v) ? (v as Entries) : {};
  } catch {
    return {};
  }
}

/** Whether the raw value holds an entry of its own for this person (not only the signed-out fallback). */
export function hasPrefs(raw: string | null | undefined, login: string | null | undefined): boolean {
  return prefsKey(login) in parse(raw);
}

export function readPrefs(raw: string | null | undefined, login: string | null | undefined): Prefs {
  const all = parse(raw);
  const mine = all[prefsKey(login)] ?? all[ANON] ?? {};
  return {
    theme: isTheme(mine.t) ? mine.t : DEFAULT_PREFS.theme,
    locale: isLocale(mine.l) ? mine.l : DEFAULT_PREFS.locale,
  };
}

/** The new raw value with this person's choice first, keeping at most a few other people's entries. */
export function writePrefs(raw: string | null | undefined, login: string | null | undefined, prefs: Prefs): string {
  const key = prefsKey(login);
  const rest = Object.entries(parse(raw)).filter(([k]) => k !== key);
  const next: Entries = Object.fromEntries([[key, { t: prefs.theme, l: prefs.locale }], ...rest].slice(0, MAX_ENTRIES));
  return encodeURIComponent(JSON.stringify(next));
}
