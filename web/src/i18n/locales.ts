export const LOCALES = ["en", "vi"] as const;
export type Locale = (typeof LOCALES)[number];
export const DEFAULT_LOCALE: Locale = "en";

export function isLocale(value: string | undefined): value is Locale {
  return value !== undefined && (LOCALES as readonly string[]).includes(value);
}

export function requestLocale(saved: string | undefined, hubDefault: string | undefined): Locale {
  if (isLocale(saved)) return saved;
  const fallback = hubDefault?.trim().toLowerCase();
  return isLocale(fallback) ? fallback : DEFAULT_LOCALE;
}

export const DEFAULT_TIME_ZONE = "Asia/Ho_Chi_Minh";
