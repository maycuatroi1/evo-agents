import { en } from "./en";
import { vi, type MessageKey } from "./vi";

export type { MessageKey } from "./vi";

export const LOCALES = ["vi", "en"] as const;
export type Locale = (typeof LOCALES)[number];
export const DEFAULT_LOCALE: Locale = "vi";

export const CATALOGS: Record<Locale, Record<MessageKey, string>> = { vi, en };

export type Vars = Record<string, string | number>;
export type Translate = (key: MessageKey, vars?: Vars) => string;

export function isLocale(value: unknown): value is Locale {
  return typeof value === "string" && (LOCALES as readonly string[]).includes(value);
}

/** The string of `key` in `locale`, with each {name} replaced by vars.name. */
export function translate(locale: Locale, key: MessageKey, vars?: Vars): string {
  const text = CATALOGS[locale][key] ?? CATALOGS[DEFAULT_LOCALE][key];
  return vars ? text.replace(/\{(\w+)\}/g, (m, name: string) => (name in vars ? String(vars[name]) : m)) : text;
}

export function translator(locale: Locale): Translate {
  return (key, vars) => translate(locale, key, vars);
}
