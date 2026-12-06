import { type BrowserContext, expect, type Page } from "@playwright/test";

import type { Account } from "./hub";

export const FAKE_GITHUB_COOKIE = "fake_github_login";
export const SESSION_COOKIE = "evo_hub_session";

export async function signInToFakeGitHub(context: BrowserContext, account: Account): Promise<void> {
  await context.addCookies([
    { name: FAKE_GITHUB_COOKIE, value: `${account.login}:${account.id}`, domain: "127.0.0.1", path: "/" },
  ]);
}

async function leaveTheApp(page: Page): Promise<void> {
  if (page.url() !== "about:blank") await page.goto("about:blank");
}

export async function signOut(page: Page): Promise<void> {
  await leaveTheApp(page);
  await page.context().clearCookies();
}

export async function signIn(page: Page, account: Account): Promise<void> {
  await leaveTheApp(page);
  await signInToFakeGitHub(page.context(), account);
  await page.goto("/login");
  await page.getByTestId("login-github").click();
  await page.waitForURL((url) => url.pathname === "/");
  await expect(page.locator("#main")).toBeVisible();
}
