import { expect, type Locator, type Page } from "@playwright/test";

const SECTION_OF: Record<string, string> = {
  goals: "goals",
  problems: "goals",
  opportunities: "goals",
  plans: "work",
  loop: "work",
  runs: "work",
  insights: "work",
  cronJobs: "work",
  kg: "knowledge",
  memories: "knowledge",
  rules: "knowledge",
  skills: "knowledge",
  systems: "agents",
  agents: "agents",
  curator: "agents",
  browser: "agents",
};

const SECTIONS = ["goals", "work", "knowledge", "agents"];
const AVATAR = new Set(["workers", "credentials", "org", "myMemories", "globalSkills"]);

function label(testId: string): string {
  return testId.replace(/^nav-/, "");
}

export function navTab(page: Page, testId: string): Locator {
  return page.getByTestId(`tab-${label(testId)}`);
}

export function navSection(page: Page, testId: string): Locator {
  return page.getByTestId(`nav-${SECTION_OF[label(testId)]}`);
}

export async function revealNavItem(page: Page, testId: string): Promise<void> {
  const item = page.getByTestId(testId);
  const menu = page.getByTestId("home-menu");
  await item.or(menu).or(page.getByTestId("nav-home")).first().waitFor({ state: "attached" });
  if ((await item.count()) === 0 && (await menu.isVisible())) await menu.click();
  await item.waitFor({ state: "attached" });
  const fold = page.locator(`[data-nav-group]:has([data-testid="${testId}"]) > [data-testid^="nav-group-"]`);
  if ((await fold.count()) > 0 && (await fold.getAttribute("aria-expanded")) === "false") await fold.click();
}

async function openTab(page: Page, testId: string, sections: string[]): Promise<void> {
  const tab = navTab(page, testId);
  for (const section of sections) {
    if ((await tab.count()) > 0) break;
    await revealNavItem(page, `nav-${section}`);
    await page.getByTestId(`nav-${section}`).click();
    await expect(page.getByTestId(`nav-${section}`)).toHaveAttribute("aria-current", "page");
  }
  await tab.click();
}

export async function openNav(page: Page, testId: string): Promise<Locator> {
  const name = label(testId);
  if (AVATAR.has(name)) {
    await page.getByTestId("user-menu").filter({ visible: true }).click();
    await page.getByTestId(`user-menu-${name}`).click();
    return page.getByTestId(`user-menu-${name}`);
  }
  const section = SECTION_OF[name];
  if (section) {
    await openTab(page, testId, [section]);
    await expect(navSection(page, testId)).toHaveAttribute("aria-current", "page");
    return navTab(page, testId);
  }
  if (name.startsWith("plugin-")) {
    const tab = navTab(page, testId);
    await expect(async () => {
      if ((await page.getByTestId(testId).count()) > 0) return;
      for (const section of SECTIONS) {
        await page.getByTestId(`nav-${section}`).click();
        await expect(page.getByTestId(`nav-${section}`)).toHaveAttribute("aria-current", "page");
        await page.getByTestId("section-tabs").waitFor({ state: "attached" });
        if ((await tab.count()) > 0) return;
      }
      throw new Error(`${testId} is in no section and not in the sidebar`);
    }).toPass({ timeout: 20_000 });
    if ((await page.getByTestId(testId).count()) === 0) {
      await tab.click();
      return tab;
    }
  }
  await revealNavItem(page, testId);
  await page.getByTestId(testId).click();
  return page.getByTestId(testId);
}

export async function expectNavCurrent(page: Page, testId: string): Promise<void> {
  const name = label(testId);
  if (SECTION_OF[name]) {
    await expect(navSection(page, testId)).toHaveAttribute("aria-current", "page");
    await expect(navTab(page, testId)).toHaveAttribute("aria-current", "page");
    return;
  }
  await expect(page.getByTestId(testId)).toHaveAttribute("aria-current", "page");
}
