import type { Locator } from "@playwright/test";

export async function expandInbox(scope: Locator) {
  for (const testId of ["inbox-run-group-toggle", "notification-toggle"]) {
    const closed = scope.locator(`[data-testid="${testId}"][aria-expanded="false"]`);
    while ((await closed.count()) > 0) await closed.first().click();
  }
}
