import { createHash } from "node:crypto";
import path from "node:path";

import { expect, test } from "./support/fixtures";
import { uniqueName } from "./support/hub";
import { liveWorker } from "./support/runs";
import { heartbeat, machineHistory, registerWorker, RUNTIMES } from "./support/workers";

/**
 * Review screenshots of the Machines view (web/DESIGN.md, Machines view): a healthy machine with three workers, one
 * whose disk fell under its reserve, one whose daemon holds runs back for want of memory, one silent for 8 days, and
 * Home's Fleet card, then the machine page of one whose disk is low soon (web/DESIGN.md, Machine page), light and dark,
 * desktop and 375 px, written to E2E_SCREENSHOT_DIR. Skipped unless it is set; like screenshots.spec.ts it asserts
 * little beyond the page being ready, and that the machine page does not scroll sideways.
 */
const dir = process.env.E2E_SCREENSHOT_DIR;

const machineKey = (name: string) => `m-${createHash("sha256").update(name).digest("hex").slice(0, 16)}`;

const health = (disk: { free_gb: number; free_pct: number; total_gb?: number; engine_gb?: number; engine_unused_gb?: number }, memory: { available_mb: number; stall_pct: number; held: boolean }) => ({
  disk: { ...disk, reserve_gb: 20 },
  cpu: { cores: 16, load1: 2.8, load5: 3.1, load15: 3.0, pressure_pct: 4 },
  memory: {
    total_mb: 32768,
    room_mb: memory.available_mb,
    ...memory,
    held_since: memory.held ? new Date(Date.now() - 20 * 60_000).toISOString() : null,
  },
});

test.describe("machines screenshots", () => {
  test.skip(!dir || Boolean(process.env.PLAYWRIGHT_BASE_URL), "set E2E_SCREENSHOT_DIR to take review screenshots");
  test.setTimeout(120_000);

  for (const scheme of ["light", "dark"] as const) {
    test(`machines view in ${scheme}`, async ({ page, member }) => {
      await page.emulateMedia({ colorScheme: scheme });
      const me = await member([{ role: "writer", maxLevel: "internal" }]);
      const project = me.projects[0];

      const studio = uniqueName("studio");
      for (const suffix of ["a", "b", "c"]) {
        await liveWorker(me, project, `${studio}-${suffix}`, 2, {
          agent: null,
          report: { machine: machineKey(studio), health: health({ free_gb: 138.1, free_pct: 59.8 }, { available_mb: 10854, stall_pct: 0, held: false }) },
        });
      }
      const builder = uniqueName("builder");
      await liveWorker(me, project, builder, 4, {
        agent: null,
        report: { machine: machineKey(builder), health: health({ free_gb: 8.2, free_pct: 3.5 }, { available_mb: 14000, stall_pct: 0, held: false }) },
      });
      const lab = uniqueName("lab");
      await liveWorker(me, project, lab, 2, {
        agent: null,
        report: { machine: machineKey(lab), health: health({ free_gb: 96.4, free_pct: 41.7 }, { available_mb: 900, stall_pct: 18, held: true }) },
      });
      const old = await registerWorker(me, { name: uniqueName("old"), projects: [project] });
      await heartbeat(old.id, { runtimes: RUNTIMES, secondsAgo: 8 * 24 * 3600 });

      const main = page.locator("#main");
      for (const [width, height, suffix] of [
        [1440, 1000, ""],
        [375, 812, "-375"],
      ] as const) {
        await page.setViewportSize({ width, height });
        await page.goto("/workers");
        await expect(main.getByTestId("machines-table")).toBeVisible();
        await expect(main.getByTestId("needs-you")).toBeVisible();
        if (width > 768) await main.getByTestId("machine-expand").last().click();
        await page.screenshot({ path: path.join(dir ?? "", `machines${suffix}-${scheme}.png`), fullPage: true });

        await page.goto("/workers?view=workers");
        await expect(main.getByTestId("workers-table")).toBeVisible();
        await page.screenshot({ path: path.join(dir ?? "", `machines-workers-view${suffix}-${scheme}.png`), fullPage: true });

        await page.goto("/today");
        await expect(main.getByTestId("fleet-machine").first()).toBeVisible();
        await page.screenshot({ path: path.join(dir ?? "", `machines-home${suffix}-${scheme}.png`), fullPage: true });
      }
    });
  }

  for (const scheme of ["light", "dark"] as const) {
    test(`machine page in ${scheme}`, async ({ page, member }) => {
      await page.emulateMedia({ colorScheme: scheme });
      const me = await member([{ role: "writer", maxLevel: "internal" }]);
      const project = me.projects[0];
      const builder = uniqueName("builder");
      const key = machineKey(builder);
      const report = {
        machine: key,
        health: health(
          { free_gb: 28.4, free_pct: 5.9, total_gb: 482, engine_gb: 81.4, engine_unused_gb: 47.1 },
          { available_mb: 10854, stall_pct: 0, held: false },
        ),
      };
      const first = await liveWorker(me, project, `${builder}-a`, 4, { agent: null, report });
      for (const suffix of ["b", "c"]) await liveWorker(me, project, `${builder}-${suffix}`, 2, { agent: null, report });
      await machineHistory(first.worker.id, { hours: 7 * 24, diskFrom: 61, diskTo: 28.4, gaps: [[340, 25], [95, 6]] });

      const main = page.locator("#main");
      for (const [width, height, suffix] of [
        [1440, 1000, ""],
        [375, 812, "-375"],
      ] as const) {
        await page.setViewportSize({ width, height });
        await page.goto(`/workers/machines/${key}`);
        await expect(main.getByTestId("machine-page")).toBeVisible();
        await expect(main.getByTestId("machine-disk-note")).toBeVisible();
        await expect(main.getByTestId("machine-chart-svg")).toHaveCount(3);
        const sideways = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
        expect(sideways).toBeLessThanOrEqual(0);
        await page.screenshot({ path: path.join(dir ?? "", `machine-page${suffix}-${scheme}.png`), fullPage: true });
        if (width > 768) {
          await main.getByTestId("machine-range-7d").click();
          await expect(page).toHaveURL(/range=7d/);
          await expect(main.getByTestId("health-cpu-chart")).toHaveAttribute("aria-label", /7/);
          await page.screenshot({ path: path.join(dir ?? "", `machine-page-7d-${scheme}.png`), fullPage: true });
          await main.getByTestId("machine-range-24h").click();
        }
      }
    });
  }
});
