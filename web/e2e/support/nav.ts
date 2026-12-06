import type { Page } from "@playwright/test";

export async function revealNavItem(page: Page, testId: string): Promise<void> {
  const item = page.getByTestId(testId);
  const menu = page.getByTestId("home-menu");
  await item.or(menu).first().waitFor({ state: "attached" });
  if ((await item.count()) === 0 && (await menu.isVisible())) await menu.click();
  await item.waitFor({ state: "attached" });
  const fold = page.locator(`[data-nav-group]:has([data-testid="${testId}"]) > [data-testid^="nav-group-"]`);
  if ((await fold.count()) > 0 && (await fold.getAttribute("aria-expanded")) === "false") await fold.click();
}
