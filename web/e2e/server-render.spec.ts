import type { APIRequestContext } from "@playwright/test";

import { expect, isDeployed, test } from "./support/fixtures";
import { uniqueName } from "./support/hub";
import { dispatch, liveWorker, seedRunPlan } from "./support/runs";

test.skip(isDeployed, "seeds runs and workers through the local stack");

async function html(request: APIRequestContext, path: string): Promise<string> {
  const response = await request.get(path);
  expect(response.status(), path).toBe(200);
  return response.text();
}

function holds(page: string, pattern: string | RegExp): boolean {
  return typeof pattern === "string" ? page.includes(pattern) : pattern.test(page);
}

test("Today, Workers and a project's Runs arrive from the server with their data", async ({ page, member }) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const project = me.projects[0];
  await seedRunPlan(me, project);
  const live = await liveWorker(me, project, uniqueName("ssr"));
  const [run] = await dispatch(me, project, ["2"]);

  const home = await html(page.request, "/today");
  expect.soft(holds(home, new RegExp(`data-testid="home-project"[^>]*data-project="${project}"`)), "Today's Projects card").toBe(true);
  expect.soft(holds(home, new RegExp(`data-testid="fleet-machine"[^>]*data-machine-key="${live.worker.name}\\.local"`)), "Today's Fleet card").toBe(true);
  expect.soft(holds(home, 'data-testid="home-metrics"'), "Today's metric strip").toBe(true);

  const machines = await html(page.request, "/workers");
  expect.soft(holds(machines, `data-machine-name="${live.worker.name}.local"`), "the machines list").toBe(true);
  const workers = await html(page.request, "/workers?view=workers");
  expect.soft(holds(workers, `data-worker-name="${live.worker.name}"`), "the workers list").toBe(true);

  const runs = await html(page.request, `/p/${project}/runs?state=all`);
  expect.soft(holds(runs, `data-run-id="${run.id}"`), "the runs list").toBe(true);
  expect.soft(holds(runs, 'data-testid="runs-summary"'), "the runs summary").toBe(true);

  const problems: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") problems.push(`console: ${message.text()}`);
  });
  page.on("pageerror", (error) => problems.push(`page: ${error.message}`));
  for (const width of [1440, 375]) {
    await page.setViewportSize({ width, height: 900 });
    for (const path of ["/", "/workers", `/p/${project}/runs`]) {
      await page.goto(path);
      await expect(page.getByTestId("palette-trigger-key")).toBeAttached();
      await expect(page.locator("#main").getByTestId("state-loading")).toHaveCount(0);
    }
  }
  expect(problems).toEqual([]);
});
