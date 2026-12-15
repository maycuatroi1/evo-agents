import type { Locator, Page } from "@playwright/test";

import { expectNoSeriousViolations } from "./support/a11y";
import { signIn } from "./support/auth";
import { expect, isDeployed, test } from "./support/fixtures";
import { type Account, HubAdmin, newAccount, uniqueName } from "./support/hub";
import { enablePlugin, installedSample } from "./support/plugins";
import { planRunUnderway, seedPlanRunPlan } from "./support/runs";

test.skip(isDeployed, "seeds plugins and a waiting decision through the local stack");
test.use({ uiLocale: "en" });
test.describe.configure({ mode: "serial" });

const MENU_MAX = 15;
const PLUGINS = 17;
const CLI_COMMAND = "evo-agents hub";
const SIZES = [
  { name: "1280 px", width: 1280, height: 900 },
  { name: "375 px", width: 375, height: 812 },
];
const CORE_MENU = {
  reader: ["nav-home", "nav-inbox", "nav-overview", "nav-goals", "nav-work", "nav-knowledge", "nav-agents", "nav-plugins"],
  writer: ["nav-home", "nav-inbox", "nav-overview", "nav-goals", "nav-work", "nav-knowledge", "nav-agents", "nav-plugins"],
} as const;

type Seed = { project: string; reader: Account; writer: Account; plugins: string[] };

let seed: Seed;

test.beforeAll(async () => {
  test.setTimeout(600_000);
  const admin = new HubAdmin();
  const project = uniqueName("menu");
  await admin.registerProject(project);
  const reader = newAccount("menu-reader");
  const writer = newAccount("menu-writer");
  await admin.grant(project, reader.login, "reader", "internal");
  await admin.grant(project, writer.login, "writer", "internal");
  const owner = newAccount("menu-admin");
  await admin.grant(project, owner.login, "admin", "internal");
  const plugins: string[] = [];
  for (let n = 0; n < PLUGINS; n++) plugins.push(await installedSample("menu"));
  for (const id of plugins) await enablePlugin(owner, project, id);
  await seedPlanRunPlan(writer, project);
  await planRunUnderway(writer, project, uniqueName("menu"), { waiting: true });
  seed = { project, reader, writer, plugins };
});

async function menuOf(page: Page, narrow: boolean): Promise<Locator> {
  if (!narrow) return page.getByRole("navigation", { name: "Main navigation" });
  const sheet = page.getByRole("dialog", { name: "Main navigation" });
  await expect(async () => {
    if (!(await sheet.isVisible())) await page.getByRole("button", { name: "Show or hide the sidebar" }).click();
    await expect(sheet).toBeVisible({ timeout: 2_000 });
  }).toPass();
  return sheet;
}

async function closeMenu(page: Page): Promise<void> {
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Main navigation" })).toBeHidden();
}

async function menuLinks(page: Page, narrow: boolean): Promise<{ testId: string; href: string }[]> {
  const menu = await menuOf(page, narrow);
  const links = await menu.locator('a[data-testid^="nav-"]').evaluateAll((nodes) =>
    nodes.map((node) => ({ testId: node.getAttribute("data-testid") ?? "", href: node.getAttribute("href") ?? "" })),
  );
  if (narrow) await closeMenu(page);
  return links;
}

async function bellNumber(page: Page): Promise<string> {
  const count = page.getByTestId("inbox-bell-count");
  return (await count.count()) > 0 ? ((await count.textContent()) ?? "") : "0";
}

async function navInboxNumber(page: Page, narrow: boolean): Promise<string> {
  const menu = await menuOf(page, narrow);
  const count = menu.getByTestId("nav-inbox-count");
  const text = (await count.count()) > 0 ? ((await count.textContent()) ?? "") : "0";
  if (narrow) await closeMenu(page);
  return text;
}

for (const role of ["writer", "reader"] as const) {
  for (const size of SIZES) {
    test(`the ${role} menu at ${size.name}: at most ${MENU_MAX} items, the set of the role, every item opens clean`, async ({ page }) => {
      test.setTimeout(300_000);
      const narrow = size.width < 768;
      await page.setViewportSize({ width: size.width, height: size.height });
      await signIn(page, seed[role]);
      await page.goto(`/p/${seed.project}`);
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();

      const expectedPages = MENU_MAX - CORE_MENU[role].length;
      await expect
        .poll(async () => {
          const found = await menuLinks(page, narrow);
          return [found.filter((link) => !link.testId.startsWith("nav-plugin-")).length, found.length];
        }, { message: "the menu settles once the project's setup and plugins have loaded" })
        .toEqual([CORE_MENU[role].length, MENU_MAX]);
      const links = await menuLinks(page, narrow);
      const core = links.filter((link) => !link.testId.startsWith("nav-plugin-")).map((link) => link.testId);
      const pages = links.filter((link) => link.testId.startsWith("nav-plugin-"));
      expect(links.length, `menu items: ${links.map((link) => link.testId).join(", ")}`).toBeLessThanOrEqual(MENU_MAX);
      expect(core).toEqual([...CORE_MENU[role]]);
      expect(pages.length, "plugin pages fill the room the core menu leaves").toBe(expectedPages);
      for (const link of pages) expect(seed.plugins.some((id) => link.testId.startsWith(`nav-plugin-${id}-`))).toBe(true);

      for (const link of links) {
        await page.goto(link.href);
        await expect(page.getByRole("heading", { level: 1 }).or(page.getByTestId("plugin-frame")).first()).toBeVisible();
        const text = await page.locator("body").innerText();
        expect(text, `${link.testId} (${link.href}) tells the person to type a CLI command`).not.toContain(CLI_COMMAND);
        await expectNoSeriousViolations(page, `${role} ${size.name} ${link.testId}`);
      }

      await page.goto(`/p/${seed.project}`);
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
      const waiting = role === "writer" ? "1" : "0";
      await expect(page.getByTestId("inbox-bell")).toHaveAttribute("data-needs-you", waiting);
      expect(await bellNumber(page)).toBe(waiting);
      expect(await navInboxNumber(page, narrow)).toBe(waiting);

      await page.goto("/inbox");
      await expect(page.getByRole("heading", { level: 1, name: "Inbox" })).toBeVisible();
      const inbox = page.locator("#main");
      const listed = await inbox.getByTestId("inbox-waiting").getByTestId("notification").count();
      expect(String(listed)).toBe(waiting);
      expect(await bellNumber(page)).toBe(waiting);
      expect(await navInboxNumber(page, narrow)).toBe(waiting);
    });
  }
}
