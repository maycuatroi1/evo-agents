import { test as base } from "@playwright/test";

import type { Locale } from "../../src/i18n/locales";

import { PIXEL_PNG } from "./agents";
import { signIn } from "./auth";
import { DEPLOYED_BASE_URL } from "./env";
import { type Account, HubAdmin, newAccount, type Role, uniqueName } from "./hub";
import { setUiLocale } from "./locale";

type Grant = { role: Role; maxLevel: string };

export const GITHUB_AVATARS = "https://avatars.githubusercontent.com";

export type Member = Account & { projects: string[] };

type Options = {
  uiLocale: Locale | null;
};

type Fixtures = {
  signInAs: (account: Account) => Promise<void>;
  member: (grants?: Grant[]) => Promise<Member>;
};

type WorkerFixtures = { admin: HubAdmin };

export const test = base.extend<Options & Fixtures, WorkerFixtures>({
  uiLocale: [null, { option: true }],
  context: async ({ context, uiLocale }, use) => {
    if (uiLocale) await setUiLocale(context, uiLocale);
    if (DEPLOYED_BASE_URL === null) {
      await context.route(`${GITHUB_AVATARS}/**`, (route) => route.fulfill({ status: 200, contentType: "image/png", body: PIXEL_PNG }));
    }
    await use(context);
  },
  admin: [
    async ({}, use) => {
      await use(new HubAdmin());
    },
    { scope: "worker" },
  ],
  signInAs: async ({ page }, use) => {
    await use((account) => signIn(page, account));
  },
  member: async ({ page, admin }, use) => {
    await use(async (grants = [{ role: "reader", maxLevel: "internal" }]) => {
      const account = newAccount("member");
      const projects: string[] = [];
      for (const grant of grants) {
        const project = uniqueName("proj");
        await admin.registerProject(project);
        await admin.grant(project, account.login, grant.role, grant.maxLevel);
        projects.push(project);
      }
      await signIn(page, account);
      return { ...account, projects };
    });
  },
});

export { expect } from "@playwright/test";

export const isDeployed = DEPLOYED_BASE_URL !== null;
