import type { BrowserContext } from "@playwright/test";

import type { Locale } from "../../src/i18n/locales";
import { LOCALE_COOKIE } from "../../src/lib/config";

import { BASE_URL } from "./env";

export async function setUiLocale(context: BrowserContext, locale: Locale): Promise<void> {
  await context.addCookies([{ name: LOCALE_COOKIE, value: locale, url: BASE_URL, sameSite: "Lax" }]);
}
