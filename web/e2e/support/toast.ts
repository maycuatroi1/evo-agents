import type { Locator, Page } from "@playwright/test";

export function toast(page: Page, text: string | RegExp): Locator {
  return page.getByTestId("toast").filter({ hasText: text });
}
