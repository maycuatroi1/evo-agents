import type { Locator, Page } from "@playwright/test";

import { call } from "../src/lib/api/client";

import { createAgentByApi, poolAccountsOf } from "./support/agents";
import { signOut } from "./support/auth";
import { expectNoSeriousViolations } from "./support/a11y";
import {
  agentAnswers,
  chatHeartbeat,
  chatSession,
  chatWorker,
} from "./support/chats";
import { expect, isDeployed, type Member, test } from "./support/fixtures";
import {
  bearerClient,
  machineToken,
  newAccount,
  uniqueName,
} from "./support/hub";
import { open } from "./support/plans";
import {
  askWait,
  chooseRunAction,
  claimRun,
  COMMIT,
  dispatch,
  eventsOf,
  HARNESS_REPO,
  leaseCredentials,
  liveWorker,
  LONG_PLAN_RUN_PLAN,
  openPlanStepFolds,
  openRunDetails,
  PLAN_RUN_BRANCH,
  PLAN_RUN_PLAN,
  PLAN_RUN_TITLES,
  planRunBody,
  planRunUnderway,
  reportState,
  RUN_PLAN,
  runControl,
  runOf,
  runPath,
  runRow,
  runToReview,
  say,
  seedLongPlanRunPlan,
  seedPlanRunPlan,
  seedRunPlan,
  sendEvents,
  startRun,
  tool,
  uploadDiff,
  workerInbox,
} from "./support/runs";
import {
  localAsk,
  localEvents,
  localState,
  registerLocal,
} from "./support/local";
import {
  putSecretByApi,
  recordResponses,
  runCredentialsOf,
  secretValue,
} from "./support/secrets";
import { toast } from "./support/toast";

test.skip(isDeployed, "runs a fake worker against the local stack");

function main(page: Page) {
  return page.locator("#main");
}

function logOf(page: Page) {
  return main(page).getByTestId("log-lines");
}

function line(page: Page, text: string) {
  return logOf(page).getByTestId("log-line").filter({ hasText: text });
}

function traceOf(page: Page) {
  return main(page).getByTestId("trace");
}

function logPath(project: string, id: number) {
  return `${runPath(project, id)}?view=log`;
}

async function runningRun(me: Member, steps = ["2"]) {
  const project = me.projects[0];
  await seedRunPlan(me, project);
  const live = await liveWorker(me, project, uniqueName("laptop"));
  const runs = await dispatch(me, project, steps);
  const run = runs[0];
  expect((await claimRun(live))?.id).toBe(run.id);
  await startRun(live, run.id);
  return { project, live, run, runs };
}

const DIFF = [
  "diff --git a/src/queue.ts b/src/queue.ts",
  "index 1111111..2222222 100644",
  "--- a/src/queue.ts",
  "+++ b/src/queue.ts",
  "@@ -1,3 +1,4 @@",
  " import { db } from './db';",
  "-export function claim() {}",
  "+export function claim(worker: string) {",
  "+  return db.lease(worker);",
  " }",
  "diff --git a/docs/queue.md b/docs/queue.md",
  "new file mode 100644",
  "--- /dev/null",
  "+++ b/docs/queue.md",
  "@@ -0,0 +1 @@",
  "+# Queue",
  "",
].join("\n");

test("the runs list leads to the run, whose log shows a new line within 2 seconds, filtered and searched", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, live, run } = await runningRun(me);
  await sendEvents(live, run.id, [
    say("Reading plan rollout."),
    tool("Bash", "pytest -q tests/hub/test_queue.py"),
    {
      kind: "system",
      body: { text: "verify: `pnpm test` exited 0 after 900 ms", exit_code: 0 },
    },
  ]);
  const { last_seq: total } = await runOf(me, project, run.id);

  await open(page, `/p/${project}/runs`);
  await runRow(page, run.id).getByTestId("run-link").click();
  await page.waitForURL(`**${runPath(project, run.id)}`);
  await expect(main(page).getByRole("heading", { level: 1 })).toContainText(
    `Run #${run.id}`,
  );
  await expect(
    page.getByRole("navigation", { name: "Current location" }),
  ).toContainText(`#${run.id}`);
  await expect(main(page).getByTestId("run-detail")).toHaveAttribute(
    "data-state",
    "running",
  );
  await expect(main(page).getByTestId("run-timeline")).toHaveCount(0);
  await expect(main(page).getByTestId("run-status-line")).toContainText(
    `Running for`,
  );
  await expect(main(page).getByTestId("run-status-line")).toContainText(
    `on ${live.worker.name}`,
  );
  await expect(main(page).getByTestId("run-status-line")).toHaveClass(
    /\bsr-only\b/,
  );
  await openRunDetails(page);
  await expect(main(page).getByTestId("run-worker")).toHaveText(
    live.worker.name,
  );

  const trace = traceOf(page);
  await expect(main(page).getByTestId("run-tab-trace")).toHaveAttribute(
    "aria-selected",
    "true",
  );
  const tabList = main(page).getByRole("tablist", { name: "Session view" });
  expect(
    await tabList.evaluate((list) => list.scrollHeight - list.clientHeight),
  ).toBe(0);
  await expect(trace).toHaveAttribute("role", "log");
  await expect(trace).toHaveAttribute("aria-live", "polite");
  await expect(main(page).getByTestId("log-status")).toHaveAttribute(
    "data-status",
    "live",
  );
  await expect(trace.getByTestId("trace-message")).toHaveText(
    "Reading plan rollout.",
  );
  const group = trace.getByTestId("trace-group");
  await expect(group).toHaveAttribute("data-intent", "test");
  await expect(group).toHaveAttribute("data-running", "true");
  await expect(group.getByTestId("trace-group-title")).toHaveText("Ran tests");
  await expect(group.getByTestId("trace-group-detail")).toHaveText(
    "pytest -q tests/hub/test_queue.py",
  );
  await expect(group.getByTestId("trace-tool")).toHaveCount(0);
  await group.getByTestId("trace-group-toggle").click();
  await expect(group.getByTestId("trace-group-toggle")).toHaveAttribute(
    "aria-expanded",
    "true",
  );
  await expect(trace.getByTestId("trace-tool")).toHaveAttribute(
    "data-status",
    "in_progress",
  );
  await expect(trace.getByTestId("trace-tool-running")).toBeVisible();
  await expect(trace.getByTestId("trace-tool-arg")).toHaveText(
    "pytest -q tests/hub/test_queue.py",
  );
  await expect(trace).toContainText("Leased to Running");
  await expect(trace).toContainText(
    "verify: `pnpm test` exited 0 after 900 ms",
  );
  await expect(trace.getByTestId("trace-typing")).toBeVisible();

  await sendEvents(live, run.id, [say("Moving the fake clock forward 301 s.")]);
  await expect(
    trace
      .getByTestId("trace-message")
      .filter({ hasText: "Moving the fake clock forward 301 s." }),
  ).toBeInViewport({ timeout: 2_000 });

  await main(page).getByRole("tab", { name: "Raw log" }).click();
  await expect(page).toHaveURL(
    new RegExp(`${runPath(project, run.id)}\\?view=log$`),
  );
  const log = logOf(page);
  await expect(log).toHaveAttribute("role", "log");
  await expect(log).toHaveAttribute("aria-live", "polite");
  await expect(log.getByTestId("log-line")).toHaveCount(total + 1);
  await expect(line(page, "Reading plan rollout.")).toHaveAttribute(
    "data-kind",
    "agent_message_chunk",
  );
  await expect(line(page, "Leased to Running")).toHaveAttribute(
    "data-kind",
    "state",
  );
  await expect(
    line(page, "Moving the fake clock forward 301 s."),
  ).toBeVisible();

  const facets = main(page).getByTestId("log-facets");
  await facets.getByRole("button", { name: /^Tools/ }).click();
  await expect(log.getByTestId("log-line")).toHaveCount(1);
  await expect(log.getByTestId("log-line")).toHaveAttribute(
    "data-kind",
    "tool_call",
  );
  await expect(log.getByTestId("log-line")).toContainText(
    "Bash: pytest -q tests/hub/test_queue.py",
  );
  await facets.getByRole("button", { name: /^All/ }).click();
  await main(page).getByTestId("log-search").fill("FAKE clock");
  await expect(log.getByTestId("log-line")).toHaveCount(1);
  await expect(log.locator("mark")).toHaveText("fake clock");
  await expect(main(page).getByTestId("log-count")).toHaveText(
    `1 of ${total + 1} lines`,
  );
  await main(page).getByTestId("log-search").fill("no such words");
  await expect(main(page).getByTestId("log-empty")).toHaveText(
    "No line matches the filter or the search.",
  );
  await main(page).getByTestId("log-search").fill("");
  await expect(log.getByTestId("log-line")).toHaveCount(total + 1);

  await main(page).getByTestId("log-pause").click();
  await expect(main(page).getByTestId("log-pause")).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await sendEvents(live, run.id, [say("Sent while the display was paused.")]);
  await expect(main(page).getByTestId("log-paused")).toHaveText(
    "Display paused: 1 new line waits.",
  );
  await expect(line(page, "Sent while the display was paused.")).toHaveCount(0);
  await main(page).getByTestId("log-pause").click();
  await expect(line(page, "Sent while the display was paused.")).toBeVisible();

  await log.scrollIntoViewIfNeeded();
  await sendEvents(
    live,
    run.id,
    Array.from({ length: 60 }, (_, index) => say(`Progress note ${index + 1}`)),
  );
  await expect(line(page, "Progress note 60")).toBeInViewport();
  const follow = main(page).getByTestId("log-follow");
  await expect(follow).toHaveAttribute("aria-pressed", "true");
  await log.hover();
  await page.mouse.wheel(0, -2_000);
  await expect(follow).toHaveAttribute("aria-pressed", "false");
  await sendEvents(live, run.id, [say("Arrived while not following.")]);
  await expect(line(page, "Arrived while not following.")).not.toBeInViewport();
  await follow.click();
  await expect(follow).toHaveAttribute("aria-pressed", "true");
  await expect(line(page, "Arrived while not following.")).toBeInViewport();
});

test("a dropped stream reconnects with Last-Event-ID and shows no line twice", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, live, run } = await runningRun(me);
  await sendEvents(live, run.id, [say("first"), say("second"), say("third")]);
  const before = await eventsOf(me, project, run.id);

  const lastEventIds: (string | null)[] = [];
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Network.enable");
  cdp.on("Network.requestWillBeSentExtraInfo", (event) => {
    const headers = Object.fromEntries(
      Object.entries(event.headers).map(([key, value]) => [
        key.toLowerCase(),
        String(value),
      ]),
    );
    if (headers.accept === "text/event-stream")
      lastEventIds.push(headers["last-event-id"] ?? null);
  });

  let fulfilled = 0;
  await page.route(
    `**/v1/projects/${project}/runs/${run.id}/stream**`,
    async (route) => {
      if (fulfilled > 0) return route.continue();
      fulfilled += 1;
      const frames = before.events.map(
        (event) => `id: ${event.seq}\ndata: ${JSON.stringify(event)}\n\n`,
      );
      await route.fulfill({
        status: 200,
        headers: {
          "content-type": "text/event-stream",
          "cache-control": "no-cache",
        },
        body: `retry: 200\n\n${frames.join("")}${frames.at(-1)}`,
      });
    },
  );

  await open(page, logPath(project, run.id));
  await expect.poll(() => lastEventIds.length).toBeGreaterThanOrEqual(1);
  expect(lastEventIds[0]).toBe(String(before.last_seq));

  await sendEvents(live, run.id, [say("after the reconnect")]);
  await expect(line(page, "after the reconnect")).toBeVisible({
    timeout: 2_000,
  });
  await expect(main(page).getByTestId("log-status")).toHaveAttribute(
    "data-status",
    "live",
  );
  const seqs = await logOf(page)
    .getByTestId("log-line")
    .evaluateAll((rows) => rows.map((row) => row.getAttribute("data-seq")));
  expect(seqs).toEqual(
    Array.from({ length: before.last_seq + 1 }, (_, index) =>
      String(index + 1),
    ),
  );
});

test("when the stream cannot be used, the page reads the events instead", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, live, run } = await runningRun(me);
  await sendEvents(live, run.id, [say("before the outage")]);
  const { last_seq: total } = await runOf(me, project, run.id);
  await page.route(
    `**/v1/projects/${project}/runs/${run.id}/stream**`,
    (route) =>
      route.fulfill({
        status: 503,
        contentType: "application/json",
        body: '{"error":"unavailable","message":"no stream"}',
      }),
  );

  await open(page, logPath(project, run.id));
  await expect(main(page).getByTestId("log-status")).toHaveAttribute(
    "data-status",
    "polling",
  );
  await expect(main(page).getByTestId("log-paused")).toHaveText(
    "The live stream is unavailable: the page reads new lines every 1.5 seconds.",
  );
  await expect(logOf(page).getByTestId("log-line")).toHaveCount(total);
  await sendEvents(live, run.id, [say("read while polling")]);
  await expect(line(page, "read while polling")).toBeVisible({
    timeout: 4_000,
  });
  await reportState(live, run.id, {
    state: "failed",
    error: "the agent stopped",
  });
  await expect(main(page).getByTestId("log-status")).toHaveAttribute(
    "data-status",
    "ended",
    { timeout: 4_000 },
  );
  await expect(main(page).getByTestId("run-detail")).toHaveAttribute(
    "data-state",
    "failed",
  );
  await expect(main(page).getByTestId("run-status-line")).toContainText(
    "Failed after",
  );
  await openRunDetails(page);
  await expect(main(page).getByTestId("run-error-text")).toHaveText(
    "the agent stopped",
  );
});

test("a failed run shows its cause, a way into the triage thread and who could run it again", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, live, run } = await runningRun(me);
  await reportState(live, run.id, {
    state: "failed",
    error: "pnpm test exited 1",
    failure_cause: "verify_failed",
  });

  await open(page, runPath(project, run.id));
  const triage = main(page).getByTestId("run-triage");
  await expect(triage).toBeVisible();
  await expect(triage.getByTestId("run-triage-cause")).toHaveText(
    "verify_failed",
  );
  await expect(triage.getByTestId("run-triage-guessed")).toHaveCount(0);
  await expect(
    triage
      .getByTestId("run-triage-thread")
      .or(triage.getByTestId("run-triage-no-thread")),
  ).toBeVisible();
  const candidates = triage.getByTestId("run-triage-candidates");
  await expect(candidates).toBeVisible();
  await candidates.locator("summary").click();
  await expect(
    candidates.getByTestId("run-triage-worker").first(),
  ).toBeVisible();
});

test("Approve turns a run in review done, and the plan shows its step done", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, live, run } = await runningRun(me);
  await runToReview(live, run.id);

  await open(page, runPath(project, run.id));
  await expect(main(page).getByTestId("run-detail")).toHaveAttribute(
    "data-state",
    "review",
  );
  await expect(main(page).getByTestId("run-status-line")).toContainText(
    "Waiting for review for",
  );
  await expect(main(page).getByTestId("run-note-review")).toBeVisible();
  await openRunDetails(page);
  const result = main(page).getByTestId("run-result");
  await expect(result.getByTestId("run-verify")).toContainText("exit 0");
  await expect(result.getByTestId("run-verify")).toContainText("pnpm test");
  await expect(result.getByTestId("run-commit")).toContainText(
    COMMIT.slice(0, 7),
  );
  await expect(result.getByTestId("run-diffstat")).toContainText(
    "2 files, +12 -3",
  );
  await expect(result.getByTestId("run-evidence")).toContainText(
    COMMIT.slice(0, 7),
  );
  await expect(main(page).getByTestId("run-composer")).toHaveCount(0);
  await expect(main(page).getByTestId("run-takeover")).toHaveCount(0);

  await main(page).getByTestId("run-approve").click();
  await expect(toast(page, `Run #${run.id} approved`)).toContainText(
    `Step 2 of ${RUN_PLAN} is done.`,
  );
  await expect(main(page).getByTestId("run-detail")).toHaveAttribute(
    "data-state",
    "done",
  );
  await expect(main(page).getByTestId("run-status-line")).toContainText(
    "Done in",
  );
  await expect(main(page).getByTestId("log-status")).toHaveAttribute(
    "data-status",
    "ended",
  );
  await expect(traceOf(page)).toContainText("Review to Done, by the owner");
  await expect(main(page).getByTestId("run-approve")).toHaveCount(0);
  await expect(main(page).getByTestId("run-rerun")).toBeVisible();
  expect((await runOf(me, project, run.id)).state).toBe("done");

  await open(page, `/p/${project}/plans/${RUN_PLAN}`);
  await expect(
    page.getByTestId("board-column-done").locator('[data-step="2"]'),
  ).toBeVisible();
});

test("Cancel stops a queued run at once, and asks the worker to stop a running one", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, live, run, runs } = await runningRun(me, ["2", "4"]);
  const queued = runs[1];

  await open(page, runPath(project, queued.id));
  await expect(main(page).getByTestId("run-detail")).toHaveAttribute(
    "data-state",
    "queued",
  );
  await expect(
    main(page).locator('[data-testid="run-phase"][data-phase="queued"]'),
  ).toHaveAttribute("data-status", "current");
  await chooseRunAction(page, "run-cancel");
  let dialog = page.getByTestId("cancel-run-dialog");
  await expect(dialog).toContainText("stops at once");
  await dialog.getByTestId("cancel-run-dialog-confirm").click();
  await expect(dialog).toBeHidden();
  await expect(toast(page, `Run #${queued.id} cancelled`)).toBeVisible();
  await expect(main(page).getByTestId("run-detail")).toHaveAttribute(
    "data-state",
    "cancelled",
  );
  await expect(
    main(page).locator('[data-testid="run-phase"][data-status="stopped"]'),
  ).toHaveAttribute("data-phase", "queued");

  await open(page, runPath(project, run.id));
  await chooseRunAction(page, "run-cancel");
  dialog = page.getByTestId("cancel-run-dialog");
  await expect(dialog).toContainText("next heartbeat");
  await dialog.getByTestId("cancel-run-dialog-confirm").click();
  await expect(toast(page, `Cancel of run #${run.id} asked`)).toContainText(
    "next heartbeat",
  );
  await expect(main(page).getByTestId("run-note-cancel")).toBeVisible();
  await expect(main(page).getByTestId("run-actions-menu")).toHaveCount(0);
  await expect(page.getByTestId("run-cancel")).toHaveCount(0);
  await expect(main(page).getByTestId("run-composer")).toHaveCount(0);
  expect(await runControl(live, run.id)).toMatchObject({
    held: true,
    cancel: true,
  });

  await reportState(live, run.id, { state: "cancelled" });
  await expect(main(page).getByTestId("run-detail")).toHaveAttribute(
    "data-state",
    "cancelled",
    { timeout: 4_000 },
  );
  await expect(main(page).getByTestId("run-status-line")).toContainText(
    "Cancelled after",
  );
  await expect(main(page).getByTestId("run-timeline")).toHaveCount(0);
  await expect(main(page).getByTestId("log-status")).toHaveAttribute(
    "data-status",
    "ended",
  );
  await expect(main(page).getByTestId("run-rerun")).toBeVisible();
});

test("a message from the owner shows in the log and waits in the run's inbox", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, live, run } = await runningRun(me);
  await open(page, runPath(project, run.id));
  const composer = main(page).getByTestId("run-composer");
  await composer.getByTestId("run-composer-send").click();
  await expect(composer.getByTestId("run-composer-problem")).toHaveText(
    "Type a message first.",
  );

  const text = "Also cover the revoked-token case, với tiếng Việt.";
  await composer.getByTestId("run-composer-text").fill(text);
  await composer.getByTestId("run-composer-send").click();
  await expect(composer.getByTestId("run-composer-sent")).toContainText(
    "Sent.",
  );
  await expect(composer.getByTestId("run-composer-text")).toHaveValue("");
  await expect(
    traceOf(page).getByTestId("trace-item").filter({ hasText: text }),
  ).toHaveAttribute("data-type", "user");
  await expect(
    traceOf(page).getByTestId("trace-item").filter({ hasText: text }),
  ).toContainText("You");
  await expect(line(page, text)).toHaveAttribute("data-kind", "user_message");
  await expect(line(page, text)).toContainText(`${me.login}: ${text}`);

  expect(await workerInbox(live, run.id)).toEqual([
    expect.objectContaining({ text, sent_by: me.login }),
  ]);
  expect(await runControl(live, run.id)).toMatchObject({ inbox: 1 });
});

test("Take over shows the attach command and Remote Control, and Hand back follows", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, live, run } = await runningRun(me);
  await open(page, runPath(project, run.id));

  await main(page).getByTestId("run-takeover").click();
  const dialog = page.getByTestId("takeover-dialog");
  await expect(
    dialog.getByRole("heading", { name: `Take over run #${run.id}` }),
  ).toBeVisible();
  await expect(dialog.getByTestId("takeover-attach")).toContainText(
    `evo-agents worker attach ${run.id}`,
  );
  await expect(dialog).toContainText(
    `On ${live.worker.name}, attach to the session`,
  );
  await expect(dialog.getByTestId("takeover-remote-control")).toContainText(
    `evo-run-${run.id}`,
  );
  await dialog.getByTestId("takeover-confirm").click();
  await expect(dialog).toBeHidden();
  await expect(toast(page, `Takeover of run #${run.id} asked`)).toBeVisible();
  await expect(main(page).getByTestId("run-note-takeover")).toBeVisible();
  await expect(main(page).getByTestId("run-takeover")).toHaveCount(0);
  expect(await runControl(live, run.id)).toMatchObject({ takeover: true });

  await reportState(live, run.id, { state: "interactive" });
  await expect(main(page).getByTestId("run-detail")).toHaveAttribute(
    "data-state",
    "interactive",
    { timeout: 4_000 },
  );
  await expect(main(page).getByTestId("run-note-interactive")).toContainText(
    `evo-agents worker attach ${run.id}`,
  );
  await main(page).getByTestId("run-handback").click();
  await expect(toast(page, `Hand back of run #${run.id} asked`)).toBeVisible();
  await expect(main(page).getByTestId("run-note-handback")).toBeVisible();
  expect(await runControl(live, run.id)).toMatchObject({ handback: true });
  await reportState(live, run.id, { state: "running" });
  await expect(main(page).getByTestId("run-detail")).toHaveAttribute(
    "data-state",
    "running",
    { timeout: 4_000 },
  );
  await expect(main(page).getByTestId("run-takeover")).toBeVisible();
});

test("someone other than the owner reads the run but gets no message box, no Take over and no Cancel", async ({
  page,
  member,
  admin,
  signInAs,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, live, run } = await runningRun(me);
  await sendEvents(live, run.id, [say("visible to every reader")]);
  const other = newAccount("colleague");
  await admin.grant(project, other.login, "writer", "internal");
  await signOut(page);
  await signInAs(other);

  await open(page, runPath(project, run.id));
  await expect(traceOf(page).getByTestId("trace-message")).toHaveText(
    "visible to every reader",
  );
  await expect(main(page).getByTestId("run-note-owner")).toContainText(
    `Only ${me.login}, who dispatched this run`,
  );
  await expect(main(page).getByTestId("run-composer")).toHaveCount(0);
  await expect(main(page).getByTestId("run-takeover")).toHaveCount(0);
  await expect(main(page).getByTestId("run-actions-menu")).toHaveCount(0);
  await expect(page.getByTestId("run-cancel")).toHaveCount(0);
  await openRunDetails(page, { all: true });
  await expect(main(page).getByTestId("run-worker")).toHaveText(
    live.worker.name,
  );
  await expect(
    main(page).getByTestId("run-worker").getByRole("link"),
  ).toHaveCount(0);
});

test("the owner sees the credentials the run got, never a value, and nobody else sees them", async ({
  page,
  member,
  admin,
  signInAs,
}) => {
  const me = await member([{ role: "admin", maxLevel: "internal" }]);
  const project = me.projects[0];
  const oauth = secretValue("oauth");
  const git = secretValue("git");
  await putSecretByApi(me, "claude-oauth", {
    kind: "env",
    env_var: "CLAUDE_CODE_OAUTH_TOKEN",
    projects: [project],
    value: oauth,
  });
  await putSecretByApi(me, "github-org", {
    kind: "git",
    url_prefix: "https://github.com/example-org",
    projects: [project],
    value: git,
  });
  await poolAccountsOf(me, project, ["claude-oauth"]);
  const { live, run } = await runningRun(me);
  const leased = await leaseCredentials(live, run.id);
  expect(
    Object.fromEntries(leased.leases.map((lease) => [lease.name, lease.value])),
  ).toEqual({ "@pool.mine:claude-oauth": oauth, "github-org": git });
  const received = recordResponses(page);

  await open(page, runPath(project, run.id));
  await openRunDetails(page);
  await expect(main(page).getByTestId("run-credentials")).toHaveCount(0);
  await openRunDetails(page, { all: true });
  const card = main(page).getByTestId("run-credentials");
  await expect(
    card.getByRole("heading", { name: "Credentials" }),
  ).toBeVisible();
  await expect(card.getByTestId("run-lease-item")).toHaveCount(2);
  const env = card
    .getByTestId("run-lease-item")
    .filter({ hasText: "claude-oauth" });
  await expect(env.getByTestId("run-lease-provider")).toHaveText("Your secret");
  await expect(env.getByTestId("run-lease-target")).toHaveText(
    "CLAUDE_CODE_OAUTH_TOKEN",
  );
  await expect(env.getByTestId("run-lease-issued")).toContainText(
    live.worker.name,
  );
  await expect(env.getByTestId("run-lease-expires")).toHaveText("no end");
  await expect(env.getByTestId("run-lease-revoked")).toHaveText("not yet");
  await expect(env.getByTestId("run-lease-state")).toHaveText("Out");
  const repo = card
    .getByTestId("run-lease-item")
    .filter({ hasText: "github-org" });
  await expect(repo.getByTestId("run-lease-target")).toHaveText(
    "https://github.com/example-org/api",
  );
  await expect(repo.getByTestId("run-lease-state")).toHaveText("Out");

  await reportState(live, run.id, {
    state: "failed",
    error: "the agent stopped",
  });
  await expect(main(page).getByTestId("run-detail")).toHaveAttribute(
    "data-state",
    "failed",
    { timeout: 4_000 },
  );
  await expect(
    card.locator('[data-testid="run-lease-item"][data-state="revoked"]'),
  ).toHaveCount(2, { timeout: 10_000 });
  await expect(env.getByTestId("run-lease-state")).toHaveText("Revoked");
  await expect(env.getByTestId("run-lease-revoked")).not.toHaveText("not yet");

  const html = await page.content();
  expect(html).not.toContain(oauth);
  expect(html).not.toContain(git);
  for (const body of await received()) {
    expect(
      body.includes(oauth) || body.includes(git),
      "a response the browser received holds a value",
    ).toBe(false);
  }

  const other = newAccount("colleague");
  await admin.grant(project, other.login, "writer", "internal");
  await signOut(page);
  await signInAs(other);
  await open(page, runPath(project, run.id));
  await openRunDetails(page, { all: true });
  await expect(main(page).getByTestId("run-details")).toBeVisible();
  await expect(main(page).getByTestId("run-credentials")).toHaveCount(0);
  const refused = await runCredentialsOf(other, project, run.id);
  expect(refused.status).toBe(403);
  expect(JSON.stringify(refused.body)).toContain(
    `only ${me.login}, who dispatched run ${run.id}`,
  );
});

async function expectExternal(link: Locator, href: string, text: string) {
  await expect(link).toHaveAttribute("href", href);
  await expect(link).toHaveAttribute("target", "_blank");
  await expect(link).toHaveAttribute("rel", "noopener noreferrer");
  await expect(link).toHaveAccessibleName(`${text} (opens in a new tab)`);
  await expect(link).toHaveText(text);
}

test("the repo and the commit lead to GitHub, and every address in the trace, the result and the credentials is a link", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const project = me.projects[0];
  await putSecretByApi(me, "github-org", {
    kind: "git",
    url_prefix: "https://github.com/example-org",
    projects: [project],
    value: secretValue("git"),
  });
  const { live, run } = await runningRun(me);
  await leaseCredentials(live, run.id);
  const pr = "https://github.com/example-org/api/pull/7";
  await sendEvents(live, run.id, [
    say(`Opened ${pr} for the review.`),
    {
      kind: "tool_call",
      body: {
        toolCallId: "call-pr",
        title: "Bash",
        kind: "execute",
        status: "pending",
        rawInput: { command: "gh pr create --fill" },
      },
    },
    {
      kind: "tool_call_update",
      body: {
        toolCallId: "call-pr",
        status: "failed",
        rawOutput: { exitCode: 1 },
        content: [
          {
            type: "content",
            content: { type: "text", text: `${pr}\njavascript:alert(1)` },
          },
        ],
      },
    },
  ]);
  await reportState(live, run.id, { state: "verifying" });
  await reportState(live, run.id, {
    state: "review",
    commit_sha: COMMIT,
    verify: [
      {
        command: "curl -fsS https://ci.example.org/health",
        exit_code: 0,
        duration_ms: 900,
      },
    ],
    summary: `Opened ${pr}.`,
  });

  await open(page, runPath(project, run.id));
  await openRunDetails(page, { all: true });
  const details = main(page).getByTestId("run-details");
  await expectExternal(
    details.getByTestId("run-repo-link"),
    "https://github.com/example-org/api",
    "api",
  );
  const result = main(page).getByTestId("run-result");
  await expectExternal(
    result.getByTestId("run-commit-sha"),
    `https://github.com/example-org/api/commit/${COMMIT}`,
    COMMIT.slice(0, 7),
  );
  await expectExternal(
    result.getByTestId("run-verify").getByRole("link"),
    "https://ci.example.org/health",
    "https://ci.example.org/health",
  );
  await expectExternal(
    result.getByTestId("run-evidence").getByRole("link", { name: /pull\/7/ }),
    pr,
    pr,
  );

  const trace = traceOf(page);
  await expect(trace.getByTestId("trace-group")).toHaveAttribute(
    "data-intent",
    "github",
  );
  await expect(trace.getByTestId("trace-group-toggle")).toHaveAttribute(
    "aria-expanded",
    "false",
  );
  await expect(trace.getByTestId("trace-group-title")).toHaveText(
    "Ran gh, 1 failed",
  );
  await expect(
    trace.getByTestId("trace-message").getByRole("link", { name: /pull\/7/ }),
  ).toHaveAttribute("href", pr);
  const output = trace.getByTestId("trace-tool-output");
  await expectExternal(output.getByRole("link"), pr, pr);
  await expect(output).toContainText("javascript:alert(1)");
  await expect(
    main(page).locator('a[href^="javascript:"], a[href^="data:"]'),
  ).toHaveCount(0);

  const credentials = main(page).getByTestId("run-credentials");
  const lease = credentials
    .getByTestId("run-lease-item")
    .filter({ hasText: "github-org" });
  await expectExternal(
    lease.getByTestId("run-lease-repo-link"),
    "https://github.com/example-org/api",
    "https://github.com/example-org/api",
  );
  await expect(
    credentials.getByTestId("run-credentials-secrets-link"),
  ).toHaveAttribute("href", "/secrets");
});

test("a plan run's repos and branches lead to their pages, a repo without an origin or on another forge says less", async ({
  page,
  member,
  admin,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const project = me.projects[0];
  await seedPlanRunPlan(me, project);
  const { run } = await planRunUnderway(me, project, uniqueName("links"));
  await admin.registerProject(project);

  await open(page, runPath(project, run.id));
  await openRunDetails(page);
  const repos = main(page).getByTestId("run-repos");
  const api = repos.locator("li").filter({ hasText: "api" });
  await expectExternal(
    api.getByTestId("run-repo-link"),
    "https://github.com/example-org/api",
    "api",
  );
  await expectExternal(
    api.getByTestId("run-branch"),
    `https://github.com/example-org/api/tree/${PLAN_RUN_BRANCH}`,
    PLAN_RUN_BRANCH,
  );
  const harness = repos.locator("li").filter({ hasText: HARNESS_REPO });
  await expect(harness.getByTestId("run-repo-name")).toHaveText(HARNESS_REPO);
  await expect(harness.getByRole("link")).toHaveCount(0);
  await expect(repos.locator("li")).toHaveText([
    `apion ${PLAN_RUN_BRANCH}`,
    `${HARNESS_REPO}on main`,
  ]);

  await admin.registerProject(project, {
    repos: [
      {
        name: "api",
        origin: "git@git.example.net:team/api.git",
        default_branch: "main",
        path: "api",
      },
    ],
  });
  await open(page, runPath(project, run.id));
  await openRunDetails(page);
  await expectExternal(
    api.getByTestId("run-repo-link"),
    "https://git.example.net/team/api",
    "api",
  );
  await expect(api.getByTestId("run-branch")).not.toHaveAttribute("href");
  await expect(api.getByRole("link")).toHaveCount(1);

  await admin.registerProject(project, {
    repos: [
      {
        name: "api",
        origin: "javascript:alert(document.domain)",
        default_branch: "main",
        path: "api",
      },
    ],
  });
  await open(page, runPath(project, run.id));
  await openRunDetails(page);
  await expect(api.getByTestId("run-repo-name")).toHaveText("api");
  await expect(repos.getByRole("link")).toHaveCount(0);
  await expect(main(page).locator('a[href^="javascript:"]')).toHaveCount(0);
});

test("the run page says each thing once: no hint of when a card fills or who sees it, and a card with nothing to show is not drawn", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, live, run } = await runningRun(me);

  await open(page, runPath(project, run.id));
  await expect(main(page).getByTestId("log-status")).toHaveAttribute(
    "data-status",
    "live",
  );
  await openRunDetails(page, { all: true });
  await expect(main(page).getByTestId("run-details")).toBeVisible();
  await expect(main(page).getByTestId("run-usage")).toHaveCount(0);
  await expect(main(page).getByTestId("run-result")).toHaveCount(0);
  const credentials = main(page).getByTestId("run-credentials");
  await expect(credentials.getByTestId("run-credentials-empty")).toHaveText(
    "None yet.",
  );
  await expect(
    credentials.getByRole("link", { name: "Secrets" }),
  ).toHaveAttribute("href", "/secrets");
  await expect(main(page).getByTestId("run-composer-hint")).toHaveText(
    `Headless run on ${live.worker.name}.`,
  );
  for (const words of [
    "Shows once the agent",
    "never a value. Only you see this",
    "Your secrets are on the",
    "Only you see this box",
  ]) {
    await expect(main(page)).not.toContainText(words);
  }
});

test("a plan run's head names its plan once, as its id, then the step in progress and how far the plan is", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const project = me.projects[0];
  await seedPlanRunPlan(me, project);
  const { run } = await planRunUnderway(me, project, uniqueName("head"));

  await open(page, runPath(project, run.id));
  const head = main(page).getByTestId("run-header");
  const planLink = head.getByTestId("run-plan-link");
  await expect(planLink).toHaveText(PLAN_RUN_PLAN);
  await expect(planLink).toHaveAttribute(
    "href",
    `/p/${project}/plans/${PLAN_RUN_PLAN}`,
  );
  await expect(head).not.toContainText(planRunBody().title);
  const step = head.getByTestId("run-current-step");
  await expect(step).toHaveText(`Step 2: ${PLAN_RUN_TITLES["2"]}`);
  await expect(step).toHaveAttribute(
    "href",
    `/p/${project}/plans/${PLAN_RUN_PLAN}/steps/2`,
  );
  await expect(head.getByTestId("run-progress-text")).toHaveText("1/4 steps");
  await expect(
    head.getByRole("progressbar", { name: "Steps of the plan done" }),
  ).toHaveAttribute("aria-valuenow", "1");
  await expect(head.getByRole("heading", { level: 1 })).toHaveText(
    `Run #${run.id}`,
  );
  await openRunDetails(page);
  await expect(main(page).getByTestId("run-plan-steps")).not.toContainText(
    "As the hub holds the plan",
  );
  await expect(main(page)).not.toContainText("Every step not done yet");

  const plain = "plain-plan";
  const api = bearerClient(await machineToken(me));
  await call(
    api.PUT("/v1/projects/{project}/plans/{plan_id}", {
      params: { path: { project, plan_id: plain } },
      body: { body: { ...planRunBody(plain), title: plain }, area: "active" },
    }),
  );
  const { run: second } = await planRunUnderway(
    me,
    project,
    uniqueName("head"),
    { dispatch: { plan_id: plain } },
  );
  await open(page, runPath(project, second.id));
  await expect(head.getByTestId("run-plan-link")).toHaveText(plain);
  expect(
    (await head.innerText()).split(plain).length - 1,
    "the head names the plan once",
  ).toBe(1);
});

test("the diff page shows the diff the worker uploaded, file by file, and downloads it", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, live, run } = await runningRun(me);
  await runToReview(live, run.id);
  await uploadDiff(live, run.id, DIFF);

  await open(page, runPath(project, run.id));
  await main(page).getByTestId("run-view-diff").click();
  await page.waitForURL(`**${runPath(project, run.id)}/diff`);
  await expect(main(page).getByRole("heading", { level: 1 })).toContainText(
    `Diff of run #${run.id}`,
  );
  await expect(
    page.getByRole("navigation", { name: "Current location" }),
  ).toContainText("Diff");
  await expect(main(page).getByTestId("diff-files")).toContainText(
    "2 files changed",
  );
  const files = main(page).getByTestId("diff-file");
  await expect(files).toHaveCount(2);
  await expect(files.nth(0)).toHaveAttribute("data-path", "src/queue.ts");
  await expect(
    files
      .nth(0)
      .getByTestId("diff-line")
      .filter({ hasText: "return db.lease(worker);" }),
  ).toHaveAttribute("data-kind", "added");
  await expect(
    files
      .nth(0)
      .getByTestId("diff-line")
      .filter({ hasText: "export function claim() {}" }),
  ).toHaveAttribute("data-kind", "removed");
  await expect(files.nth(1)).toHaveAttribute("data-path", "docs/queue.md");
  await expect(files.nth(1)).toContainText("Added");

  const [download] = await Promise.all([
    page.waitForEvent("download"),
    main(page).getByTestId("diff-download").click(),
  ]);
  expect(download.suggestedFilename()).toBe(`run-${run.id}.diff`);

  await main(page).getByTestId("diff-back").click();
  await page.waitForURL(`**${runPath(project, run.id)}`);
});

test("a run without a diff, and a run that does not exist, say so", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, run } = await runningRun(me);
  await open(page, `${runPath(project, run.id)}/diff`);
  await expect(main(page).getByTestId("diff-none")).toContainText(
    "This run has no diff",
  );
  await open(page, runPath(project, 999_999_999));
  await expect(main(page).getByTestId("state-not-found")).toContainText(
    "Run #999999999 not found",
  );
  await open(page, `/p/${project}/runs/not-a-number`);
  await expect(main(page).getByTestId("state-not-found")).toBeVisible();
});

test("past 2,000 lines the log renders only the rows in view", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, live, run } = await runningRun(me);
  await sendEvents(
    live,
    run.id,
    Array.from({ length: 2_050 }, (_, index) =>
      say(`line number ${index + 1}`),
    ),
  );
  const { last_seq: total } = await runOf(me, project, run.id);

  await open(page, logPath(project, run.id));
  const log = logOf(page);
  await expect(main(page).getByTestId("log-count")).toHaveText(
    `${total.toLocaleString("en-US")} lines`,
    { timeout: 15_000 },
  );
  await expect(log).toHaveAttribute("data-virtual", "true");
  expect(await log.getByTestId("log-line").count()).toBeLessThan(200);
  await log.scrollIntoViewIfNeeded();
  await expect(line(page, "line number 2050")).toBeInViewport();

  await sendEvents(live, run.id, [say("the newest line")]);
  await expect(line(page, "the newest line")).toBeInViewport({
    timeout: 2_000,
  });

  await main(page).getByTestId("log-search").fill("line number 20");
  await expect(main(page).getByTestId("log-count")).toHaveText(
    `62 of ${(total + 1).toLocaleString("en-US")} lines`,
  );
  await expect(log).not.toHaveAttribute("data-virtual", "true");
  await expect(log.getByTestId("log-line")).toHaveCount(62);
});

test("the Trace groups each tool call with its result by what it did, opens a failed one, folds the thinking, and the usage card adds up", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, live, run } = await runningRun(me);
  const output = Array.from(
    { length: 30 },
    (_, index) => `test_${index + 1} FAILED`,
  ).join("\n");
  const text = (value: string) => ({ type: "text", text: value });
  await sendEvents(live, run.id, [
    {
      kind: "agent_thought_chunk",
      body: {
        content: text(
          "The queue needs a lease column before claim can use it.",
        ),
      },
    },
    {
      kind: "agent_message_chunk",
      body: { content: text("I'll add the lease column, then run the tests.") },
    },
    {
      kind: "tool_call",
      body: {
        toolCallId: "toolu_edit",
        title: "Edit",
        kind: "edit",
        status: "pending",
        rawInput: {
          file_path: "src/queue.ts",
          old_string: "claim() {}",
          new_string: "claim(worker) {\n  return lease(worker);\n}",
        },
      },
    },
    { kind: "output", body: { raw: { type: "rate_limit_event" } } },
    {
      kind: "tool_call_update",
      body: {
        toolCallId: "toolu_edit",
        status: "completed",
        content: [{ type: "content", content: text("Updated src/queue.ts") }],
      },
    },
    {
      kind: "tool_call",
      body: {
        toolCallId: "toolu_test",
        title: "Bash",
        kind: "execute",
        status: "pending",
        rawInput: { command: "pytest -q", description: "Run the tests" },
      },
    },
    {
      kind: "tool_call_update",
      body: {
        toolCallId: "toolu_test",
        status: "failed",
        rawOutput: { exitCode: 1 },
        content: [{ type: "content", content: text(output) }],
      },
    },
    {
      kind: "plan",
      body: {
        entries: [
          { content: "Add the lease column", status: "completed" },
          { content: "Make the tests pass", status: "in_progress" },
        ],
      },
    },
    {
      kind: "usage_update",
      body: {
        usage: {
          input_tokens: 12,
          cache_read_input_tokens: 9000,
          cache_creation_input_tokens: 300,
          output_tokens: 240,
        },
        cost: { amount: 0.42, currency: "USD" },
      },
    },
  ]);

  await open(page, runPath(project, run.id));
  const trace = traceOf(page);
  const groups = trace.getByTestId("trace-group");
  await expect(groups).toHaveCount(2);
  await expect(groups.nth(0)).toHaveAttribute("data-intent", "edit");
  await expect(groups.nth(0).getByTestId("trace-group-title")).toHaveText(
    /^Edited 1 file\s*\+3 −1$/,
  );
  await expect(groups.nth(0).getByTestId("trace-group-detail")).toHaveText(
    "queue.ts",
  );
  await expect(groups.nth(1)).toHaveAttribute("data-intent", "test");
  await expect(groups.nth(1).getByTestId("trace-group-title")).toHaveText(
    "Ran tests, 1 failed",
  );
  await expect(groups.nth(1).getByTestId("trace-group-detail")).toHaveText(
    "pytest -q",
  );
  const tools = trace.getByTestId("trace-tool");
  await expect(tools).toHaveCount(1);
  await groups.nth(0).getByTestId("trace-group-toggle").click();
  await expect(tools).toHaveCount(2);

  const edit = tools.nth(0);
  await expect(edit).toHaveAttribute("data-status", "completed");
  await expect(edit.getByTestId("trace-tool-arg")).toHaveText("src/queue.ts");
  await expect(edit.getByTestId("trace-diffstat")).toContainText("+3 −1");
  await expect(edit).not.toHaveAttribute("open");
  await edit.getByTestId("trace-tool-arg").click();
  await expect(edit.getByTestId("trace-tool-change")).toContainText(
    "+   return lease(worker);",
  );

  const failed = tools.nth(1);
  await expect(failed).toHaveAttribute("open", "");
  await expect(failed.getByTestId("trace-exit")).toHaveText("exit 1");
  await expect(failed.getByTestId("trace-tool-arg")).toHaveText("pytest -q");
  const result = failed.getByTestId("trace-tool-output");
  await expect(result).toContainText("test_20 FAILED");
  await expect(result).not.toContainText("test_21 FAILED");
  await result
    .getByRole("button", { name: "Show the full output (30 lines)" })
    .click();
  await expect(result).toContainText("test_30 FAILED");

  const thought = trace.getByTestId("trace-thought");
  await expect(thought).toContainText(/^Thought (briefly|for)/);
  await thought.getByText(/^Thought/).click();
  await expect(thought).toContainText(
    "The queue needs a lease column before claim can use it.",
  );
  await expect(trace.getByTestId("trace-plan")).toContainText(
    "Make the tests pass",
  );
  await expect(trace.getByTestId("trace-raw-left")).toHaveText(
    "1 runtime event not shown: see the Raw log.",
  );
  await expect(trace).not.toContainText("rate_limit_event");
  await expect(trace).not.toContainText("cache_read_input_tokens");

  await openRunDetails(page);
  const usage = main(page).getByTestId("run-usage");
  await expect(usage.getByTestId("run-usage-total")).toHaveText("9,252");
  await expect(usage.getByTestId("run-usage-cost")).toHaveText(
    "$0.42 as reported",
  );
  await expect(usage.getByRole("img")).toHaveAccessibleName(
    "Cache read 97.3 percent, input 0.1, output 2.6, reasoning 0",
  );
  await expect(usage.getByTestId("run-usage-note")).toHaveText(
    "Cache write 300.",
  );

  await main(page).getByRole("tab", { name: "Raw log" }).click();
  await page.reload();
  await expect(main(page).getByTestId("run-tab-log")).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await main(page).getByTestId("run-tab-trace").click();
  await expect(page).toHaveURL(new RegExp(`${runPath(project, run.id)}$`));
});

test("plan first: the side column opens on the decision, then the plan with its current step open, and Hub access comes after Usage", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const project = me.projects[0];
  const id = "first-plan";
  await seedPlanRunPlan(me, project);
  const body = planRunBody(id);
  const api = bearerClient(await machineToken(me));
  await call(
    api.PUT("/v1/projects/{project}/plans/{plan_id}", {
      params: { path: { project, plan_id: id } },
      body: {
        body: {
          ...body,
          acceptance: [
            { id: "a1", criterion: "The dialog opens", status: "met" },
            { id: "a2", criterion: "The dialog starts the run", status: "pending" },
          ],
          steps: body.steps.map((step) =>
            step.id === 2
              ? { ...step, done_when: "A person starts a plan run from the dialog", acceptance: ["a1", "a2"] }
              : step,
          ),
        },
        area: "active",
      },
    }),
  );
  const { live, run, decision } = await planRunUnderway(me, project, uniqueName("first"), {
    waiting: true,
    dispatch: { plan_id: id, as_me: true },
  });
  await sendEvents(live, run.id, [
    {
      kind: "plan",
      body: {
        entries: [
          { content: "Read the plan", status: "completed" },
          { content: "Write the dialog", status: "in_progress" },
          { content: "Run the tests", status: "pending" },
        ],
      },
    },
    { kind: "usage_update", body: { input_tokens: 41200, output_tokens: 6800 } },
  ]);

  await open(page, runPath(project, run.id));
  const soFar = main(page).getByTestId("step-so-far");
  await expect(soFar).toContainText("Step 2 so far");
  await expect(soFar.getByTestId("so-far-done")).toContainText("Read the plan");
  await expect(soFar.getByTestId("so-far-now")).toContainText("Write the dialog");
  await expect(soFar.getByTestId("so-far-next")).toContainText("Run the tests");
  await expect(soFar.getByTestId("so-far-line")).toContainText("the agent's checklist");

  await openRunDetails(page);
  const aside = main(page).getByTestId("run-aside");
  const order = await aside.evaluate((node) =>
    ["run-decisions", "run-plan-steps", "run-usage", "run-access"].map((testId) => {
      const found = node.querySelector(`[data-testid="${testId}"]`);
      return found ? [...node.querySelectorAll("*")].indexOf(found) : -1;
    }),
  );
  expect(order.every((index) => index >= 0), `a card is missing: ${order}`).toBe(true);
  expect(order, "decision, plan, usage, Hub access").toEqual([...order].sort((a, b) => a - b));
  expect(decision).not.toBeNull();

  const plan = aside.getByTestId("run-plan-steps");
  await expect(plan.getByTestId("run-step-done-when")).toContainText("A person starts a plan run from the dialog");
  await expect(plan.getByTestId("run-step-criteria-count")).toHaveText("1 of 2 criteria met");
  await expect(plan.getByTestId("run-step-criterion")).toHaveCount(2);
  await expect(plan.getByTestId("run-step-criterion").first()).toHaveAttribute("data-met", "true");
});

test("a plan run's trace says what the agent asked, and Answer leads to the decision's card", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const project = me.projects[0];
  await seedPlanRunPlan(me, project);
  const { run, decision } = await planRunUnderway(
    me,
    project,
    uniqueName("studio"),
    { waiting: true },
  );

  await open(page, runPath(project, run.id));
  await expect(main(page).getByTestId("run-detail")).toHaveAttribute(
    "data-state",
    "waiting",
  );
  await expect(main(page).getByTestId("run-status-line")).toContainText(
    "Waiting for an answer for",
  );
  const ask = traceOf(page)
    .getByTestId("trace-item")
    .filter({ hasText: "Asked you" });
  await expect(ask).toContainText("Deploy the plan-runs build to staging now?");
  await expect(ask.getByTestId("trace-ask-link")).toHaveAttribute(
    "href",
    `#run-decision-${decision}`,
  );
  await ask.getByTestId("trace-ask-link").click();
  await expect(page).toHaveURL(new RegExp(`#run-decision-${decision}$`));
  const card = main(page).locator(`#run-decision-${decision}`);
  await expect(card).toBeInViewport();

  await card.getByTestId("decision-send").click();
  await expect(
    traceOf(page)
      .getByTestId("trace-item")
      .filter({ hasText: `You answered decision #${decision}` }),
  ).toBeVisible();
});

test("a run waiting on something else shows what it waits for, asks nobody, and its owner may still wake it, from 375 px to 1280 px, light and dark", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const project = me.projects[0];
  await seedPlanRunPlan(me, project);
  const { live, run } = await planRunUnderway(me, project, uniqueName("wait"));
  const until = new Date(Date.now() + 3 * 3600_000).toISOString();
  const reason =
    "The deploy of staging has to settle for three hours before the smoke test.";
  const wait = await askWait(live, run.id, { reason, until, step_key: "2" });
  await reportState(live, run.id, { state: "waiting" });

  await page.setViewportSize({ width: 1280, height: 900 });
  await open(page, runPath(project, run.id));
  await expect(main(page).getByTestId("run-detail")).toHaveAttribute(
    "data-state",
    "waiting",
  );
  await expect(main(page).getByTestId("run-wait-pill")).toContainText(
    "Waiting until",
  );
  await expect(main(page).getByTestId("run-wait-pill")).toHaveAttribute(
    "data-tone",
    "neutral",
  );
  await expect(main(page).getByTestId("run-status-line")).not.toContainText(
    "Waiting for an answer",
  );
  const decisions = main(page).getByTestId("run-decisions");
  await expect(decisions).toHaveAttribute("data-waits", "true");
  await expect(decisions.getByTestId("run-decision-note")).toContainText(
    "holds no worker",
  );
  await expect(decisions.getByTestId("run-decisions-count")).toHaveCount(0);
  const card = main(page)
    .locator(`#run-decision-${wait}`)
    .getByTestId("decision");
  await expect(card).toHaveAttribute("data-wait", "time");
  await expect(card.getByTestId("wait-reason")).toContainText(reason);
  await expect(card.getByTestId("wait-source")).toHaveAttribute(
    "data-kind",
    "time",
  );
  await expect(card.getByTestId("wait-node-goes-on")).toHaveAttribute(
    "data-state",
    "pending",
  );
  await expect(card.getByTestId("wait-raw")).not.toHaveAttribute("open");
  await expect(main(page)).not.toContainText("Waiting for you");
  await expect(card.getByRole("textbox")).toHaveCount(0);
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await expect(page.locator("html")).toHaveClass(
      new RegExp(`\\b${scheme}\\b`),
    );
    await expectNoSeriousViolations(
      page,
      `the wait panel at 1280 px, ${scheme}`,
    );
  }

  await page.emulateMedia({ colorScheme: "light", reducedMotion: "reduce" });
  await page.setViewportSize({ width: 375, height: 812 });
  await expect(card.getByTestId("wait-go-on")).toBeVisible();
  expect(
    await page.evaluate(
      () =>
        document.documentElement.scrollWidth -
        document.documentElement.clientWidth,
    ),
  ).toBeLessThanOrEqual(0);
  for (const id of ["wait-go-on", "wait-stop"])
    expect(
      (await card.getByTestId(id).boundingBox())!.height,
    ).toBeGreaterThanOrEqual(44);
  const moving = await card.evaluate(
    (node) =>
      node
        .getAnimations({ subtree: true })
        .filter((animation) => animation.playState === "running").length,
  );
  expect(moving).toBe(0);
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: "reduce" });
    await expect(page.locator("html")).toHaveClass(
      new RegExp(`\\b${scheme}\\b`),
    );
    await expectNoSeriousViolations(
      page,
      `the wait panel at 375 px, ${scheme}`,
    );
  }
  await page.emulateMedia({
    colorScheme: "light",
    reducedMotion: "no-preference",
  });

  await card.getByTestId("wait-go-on").click();
  const confirm = card.getByTestId("wait-confirm");
  await expect(confirm).toHaveAttribute("data-choice", "now");
  await confirm.getByTestId("wait-cancel").click();
  await expect(confirm).toHaveCount(0);
  await card.getByTestId("wait-go-on").click();
  await card.getByTestId("wait-note").fill("Staging looks settled.");
  await card.getByTestId("wait-send").click();
  await expect(toast(page, "The agent goes on now.")).toBeVisible();
  const inbox = await workerInbox(live, run.id);
  expect(JSON.stringify(inbox)).toContain("Staging looks settled.");
});

test("past 500 items the Trace renders only the ones in view, follows the newest, and offers the way back to it", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, live, run } = await runningRun(me);
  await sendEvents(
    live,
    run.id,
    Array.from({ length: 520 }, (_, index) => {
      const [title, kind] =
        index % 2 === 0 ? ["Read", "read"] : ["Edit", "edit"];
      return {
        kind: "tool_call",
        body: {
          toolCallId: `call-${index + 1}`,
          title,
          kind,
          status: "completed",
          rawInput: { file_path: `src/file-${index + 1}.ts` },
        },
      };
    }),
  );

  await open(page, runPath(project, run.id));
  const trace = traceOf(page);
  await expect(trace).toHaveAttribute("data-virtual", "true", {
    timeout: 15_000,
  });
  expect(await trace.getByTestId("trace-item").count()).toBeLessThan(120);
  expect(
    await trace
      .locator("ol")
      .first()
      .evaluate((list) => getComputedStyle(list).transitionProperty),
  ).toBe("none");
  await trace.scrollIntoViewIfNeeded();
  await expect(
    trace.getByTestId("trace-group-detail").filter({ hasText: "file-520.ts" }),
  ).toBeInViewport();
  const largestGap = () =>
    trace
      .getByTestId("trace-item")
      .evaluateAll((rows) =>
        Math.max(
          ...rows
            .slice(1)
            .map((row, index) =>
              Math.abs(
                row.getBoundingClientRect().top -
                  rows[index].getBoundingClientRect().bottom,
              ),
            ),
        ),
      );
  await expect.poll(largestGap).toBeLessThanOrEqual(1);

  await sendEvents(live, run.id, [say("the newest item")]);
  await expect(
    trace.getByTestId("trace-message").filter({ hasText: "the newest item" }),
  ).toBeInViewport({ timeout: 2_000 });

  await trace.hover();
  await page.mouse.wheel(0, -3_000);
  await expect(trace).toHaveAttribute("data-follow", "false");
  await sendEvents(live, run.id, [say("arrived while reading")]);
  await expect(
    trace
      .getByTestId("trace-message")
      .filter({ hasText: "arrived while reading" }),
  ).toHaveCount(0);
  await main(page).getByTestId("trace-latest").click();
  await expect(
    trace
      .getByTestId("trace-message")
      .filter({ hasText: "arrived while reading" }),
  ).toBeInViewport();
  await expect(trace).toHaveAttribute("data-follow", "true");
});

test("from 1280 px the session and the side column scroll on their own, as tall as the window and level at the bottom", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const project = me.projects[0];
  await seedLongPlanRunPlan(me, project);
  await putSecretByApi(me, "claude-oauth", {
    kind: "env",
    env_var: "CLAUDE_CODE_OAUTH_TOKEN",
    projects: [project],
    value: secretValue("oauth"),
  });
  await putSecretByApi(me, "github-org", {
    kind: "git",
    url_prefix: "https://github.com/example-org",
    projects: [project],
    value: secretValue("git"),
  });
  const { live, run } = await planRunUnderway(
    me,
    project,
    uniqueName("split"),
    { waiting: true, dispatch: { plan_id: LONG_PLAN_RUN_PLAN } },
  );
  await leaseCredentials(live, run.id);
  await sendEvents(
    live,
    run.id,
    Array.from({ length: 40 }, (_, index) => say(`Progress note ${index + 1}`)),
  );

  const aside = main(page).getByTestId("run-aside");
  const session = main(page).getByTestId("run-log");
  const bottom = async (locator: ReturnType<typeof main>) => {
    const box = (await locator.boundingBox())!;
    return box.y + box.height;
  };
  for (const size of [
    { width: 1440, height: 900 },
    { width: 1920, height: 1080 },
  ]) {
    await page.setViewportSize(size);
    await open(page, runPath(project, run.id));
    await openRunDetails(page, { all: true });
    await openPlanStepFolds(aside);
    await expect(aside.getByTestId("run-decision")).toBeVisible();
    await expect(aside.getByTestId("run-plan-step")).toHaveCount(11);
    await expect(aside.getByTestId("run-lease-item")).toHaveCount(2);
    await expect(traceOf(page).getByTestId("trace-message")).toContainText(
      "Progress note 40",
    );

    await page.evaluate(() =>
      window.scrollTo(0, document.documentElement.scrollHeight),
    );
    const sessionBottom = await bottom(session);
    expect(
      sessionBottom,
      `at ${size.width} px the session card ends in the window`,
    ).toBeLessThanOrEqual(size.height);
    expect(
      Math.abs(size.height - sessionBottom - 24),
      `at ${size.width} px only the 24 px gutter is under the session card`,
    ).toBeLessThanOrEqual(1);
    const composerTop = (await main(page)
      .getByTestId("run-composer")
      .boundingBox())!.y;
    expect(
      Math.abs(composerTop - (await bottom(traceOf(page)))),
      `at ${size.width} px the trace reaches the composer`,
    ).toBeLessThanOrEqual(1);

    expect(
      await aside.evaluate(
        (element) => element.scrollHeight - element.clientHeight,
      ),
    ).toBeGreaterThan(0);
    await expect(aside).toHaveRole("region");
    await expect(aside).toHaveAccessibleName(`About run #${run.id}`);
    await main(page).focus();
    for (
      let presses = 0;
      presses < 40 &&
      !(await aside.evaluate((element) => element === document.activeElement));
      presses++
    ) {
      await page.keyboard.press("Tab");
    }
    await expect(aside).toBeFocused();
    await page.keyboard.press("End");
    await expect
      .poll(() =>
        aside.evaluate(
          (element) =>
            Math.ceil(element.scrollTop + element.clientHeight) >=
            element.scrollHeight,
        ),
      )
      .toBe(true);
    await expect(
      aside.getByTestId("run-side").locator(":scope > section").last(),
    ).toHaveAttribute("data-testid", "run-details");
    const detailsBottom = await bottom(aside.getByTestId("run-details"));
    expect(
      Math.abs(detailsBottom - (await bottom(session))),
      `at ${size.width} px the two regions end level`,
    ).toBeLessThanOrEqual(1);
    expect(detailsBottom).toBeLessThanOrEqual(size.height);
    const sessionTop = (await session.boundingBox())!.y;
    await aside.evaluate((element) => element.scrollTo({ top: 0 }));
    expect(
      Math.abs(
        (await main(page).getByTestId("run-decisions").boundingBox())!.y -
          sessionTop,
      ),
    ).toBeLessThanOrEqual(1);
  }

  await page.setViewportSize({ width: 1024, height: 900 });
  await open(page, runPath(project, run.id));
  await openRunDetails(page, { all: true });
  await openPlanStepFolds(aside);
  await expect(aside.getByTestId("run-plan-step")).toHaveCount(11);
  const top = async (testId: string) =>
    (await main(page).getByTestId(testId).boundingBox())!.y;
  expect(await top("run-decisions")).toBeLessThan(await top("run-side"));
  expect(await top("run-side")).toBeLessThan(await top("run-log"));
  await expect(aside).not.toHaveAttribute("tabindex");
  expect(
    await aside.evaluate(
      (element) => element.scrollHeight - element.clientHeight,
    ),
  ).toBe(0);
});

test("from 1280 px a decision above a closed side column leaves the session its height, the page scrolling past it", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const project = me.projects[0];
  await seedPlanRunPlan(me, project);
  const { run } = await planRunUnderway(me, project, uniqueName("decision"), {
    waiting: true,
  });

  await page.setViewportSize({ width: 1280, height: 620 });
  await open(page, runPath(project, run.id));
  const decision = main(page).getByTestId("run-decisions");
  await expect(decision.getByTestId("decision-form")).toBeVisible();
  const session = main(page).getByTestId("run-log");
  await expect(
    main(page).getByTestId("run-split").getByTestId("run-decisions"),
  ).toHaveCount(0);
  const card = (await decision.boundingBox())!;
  const box = (await session.boundingBox())!;
  expect(
    card.y + card.height,
    "the decision ends above the session",
  ).toBeLessThanOrEqual(box.y);
  expect(box.height, "the session keeps its height").toBeGreaterThanOrEqual(
    479,
  );
  expect(
    await page.evaluate(() => document.documentElement.scrollHeight),
  ).toBeGreaterThan(620);
});

test("a turn of a chat session heads its page with the session's title, which turn it is and a link to each turn", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "admin", maxLevel: "internal" }]);
  const project = me.projects[0];
  const handle = uniqueName("reviewer");
  await createAgentByApi(me, project, { handle, name: "Code reviewer" });
  const live = await chatWorker(me, project, uniqueName("mini"), 1, handle);
  const asks = [
    "please fix the flaky wait test",
    "one more thing: the retries",
  ];
  const {
    runs: [first, second],
  } = await chatSession(me, handle, live, asks);
  const session = `@${handle} in Release talk: @${handle} ${asks[0]}`;

  await open(page, runPath(project, second));
  const head = main(page).getByTestId("run-session");
  await expect(head.getByTestId("run-session-title")).toHaveText(session);
  await expect(head.getByTestId("run-turn")).toHaveText("Turn 2 of 2");
  await expect(head.getByTestId("run-turn-text")).toHaveText(
    `@${handle} ${asks[1]}`,
  );
  const nav = head.getByRole("navigation", { name: "Turns of this session" });
  const links = nav.getByTestId("run-turn-link");
  await expect(links).toHaveText(["1", "2"]);
  await expect(links.nth(1)).toHaveAttribute("aria-current", "page");
  await expect(links.nth(0)).toHaveAccessibleName(
    `Turn 1: @${handle} ${asks[0]}`,
  );

  await links.nth(0).click();
  await page.waitForURL(`**${runPath(project, first)}`);
  await expect(head.getByTestId("run-turn")).toHaveText("Turn 1 of 2");
  await expect(head.getByTestId("run-turn-text")).toHaveCount(0);
  await expect(links.nth(0)).toHaveAttribute("aria-current", "page");

  await agentAnswers(live, second, "Done.");
  await chatHeartbeat(live);
  const {
    runs: [alone],
  } = await chatSession(me, handle, live, ["a new thread"]);
  await open(page, runPath(project, alone));
  await expect(head.getByTestId("run-session-title")).toHaveText(
    `@${handle} in Release talk: @${handle} a new thread`,
  );
  await expect(head.getByRole("navigation")).toHaveCount(0);
});

test.describe("in Vietnamese", () => {
  test.use({ uiLocale: "vi" });

  test("the run page keeps the English terms and says the rest in Vietnamese", async ({
    page,
    member,
  }) => {
    const me = await member([{ role: "writer", maxLevel: "internal" }]);
    const { project, run } = await runningRun(me);
    await open(page, runPath(project, run.id));
    await expect(main(page).getByRole("heading", { level: 1 })).toContainText(
      `Run #${run.id}`,
    );
    await expect(main(page).getByTestId("run-detail")).toHaveAttribute(
      "data-state",
      "running",
    );
    await expect(main(page).getByTestId("run-takeover")).toHaveText(
      "Tiếp quản",
    );
    await expect(main(page).getByTestId("log-status")).toHaveText("Trực tiếp");
    await expect(traceOf(page)).toContainText(
      "Đã nhận sang Đang chạy, do worker",
    );
    await expect(
      main(page).getByRole("tab", { name: "Log thô" }),
    ).toBeVisible();
    await expect(main(page).getByTestId("run-composer")).toContainText(
      "Nhắn cho agent",
    );
  });
});

test("a local session's run page shows its machine, account, plan, step, log and question, and none of a worker run's controls", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const project = me.projects[0];
  await seedRunPlan(me, project);
  const { run } = await registerLocal(
    me,
    project,
    "7c1d2e3f-0000-4000-8000-000000000a01",
    { profile: "work", machine: "laptop-binh" },
  );
  await localState(me, project, run.id, {
    state: "running",
    plan_id: RUN_PLAN,
    step_key: "2",
  });
  await localEvents(me, project, run.id, [say("Reading the queue module.")]);
  const decision = await localAsk(
    me,
    project,
    run.id,
    "Fix the failing queue test or skip it?",
  );

  await open(page, runPath(project, run.id));
  const view = main(page);
  await expect(view.getByTestId("run-detail")).toHaveAttribute(
    "data-kind",
    "local",
  );
  await expect(view.getByTestId("run-detail")).toHaveAttribute(
    "data-state",
    "waiting",
  );
  await expect(view.getByTestId("run-header")).toContainText("laptop-binh");
  await expect(view.getByTestId("run-status-line")).toContainText(
    "Waiting for an answer",
  );
  await openRunDetails(page);
  await expect(view.getByTestId("run-machine")).toHaveText("laptop-binh");
  await expect(view.getByTestId("run-account")).toHaveText(
    `${me.login}@example.com`,
  );
  await expect(view.getByTestId("run-claude-profile")).toHaveText("work");
  await expect(view.getByTestId("run-local-plan")).toHaveText(RUN_PLAN);
  await expect(view.getByTestId("run-local-step")).toHaveText("2");
  await expect(view.getByTestId("run-last-activity")).not.toHaveText("None");
  await expect(traceOf(page).getByTestId("trace-message")).toHaveText(
    "Reading the queue module.",
  );

  const card = view.locator(`#run-decision-${decision}`);
  await expect(
    card.getByRole("heading", {
      level: 3,
      name: "Fix the failing queue test or skip it?",
    }),
  ).toBeVisible();
  await card.getByRole("radio", { name: /Fix the test/ }).check();
  await card.getByTestId("decision-send").click();
  await expect(card.getByTestId("decision-answer-option")).toContainText(
    "Fix the test",
  );

  for (const id of [
    "run-cancel",
    "run-takeover",
    "run-handback",
    "run-approve",
    "run-rerun",
    "run-composer",
    "run-tab-terminal",
    "run-worker",
  ]) {
    await expect(view.getByTestId(id)).toHaveCount(0);
  }
  await expect(view.getByTestId("run-local-note")).toContainText(
    "The hub only shows it",
  );
});

const PROGRESS_START = Math.floor((Date.now() - 40 * 60_000) / 60_000) * 60_000;

const progressAt = (minute: number) =>
  new Date(PROGRESS_START + minute * 60_000).toISOString();

function progressEvents() {
  const toolCall = (id: string, title: string, rawInput: Record<string, unknown>) => ({
    kind: "tool_call",
    body: { toolCallId: id, title, kind: "other", status: "pending", rawInput },
  });
  const started = (body: Record<string, unknown>) => ({
    kind: "output",
    body: {
      raw: {
        type: "system",
        subtype: "task_started",
        session_id: "3f2a9c1e-0000-4000-8000-000000000001",
        ...body,
      },
    },
  });
  const at = (minute: number, event: { kind: string; body: Record<string, unknown> }) => ({
    ...event,
    at: progressAt(minute),
  });
  return [
    at(0, say("Starting.")),
    at(3, toolCall("toolu_agent1", "Agent", { description: "Model the run", subagent_type: "plan-step", prompt: "step: 1" })),
    at(
      3,
      started({
        task_id: "a1",
        task_type: "local_agent",
        description: "Model the run",
        subagent_type: "plan-step",
        tool_use_id: "toolu_agent1",
        is_backgrounded: false,
        spawn_depth: 1,
      }),
    ),
    at(12, toolCall("toolu_done1", "Bash", { command: "evo-agents worker step 1 done --evidence x" })),
    at(15, say("Working on the dialog.")),
  ];
}

async function progressRun(me: Member) {
  const project = me.projects[0];
  const id = "progress-plan";
  await seedPlanRunPlan(me, project);
  const body = planRunBody(id);
  const api = bearerClient(await machineToken(me));
  await call(
    api.PUT("/v1/projects/{project}/plans/{plan_id}", {
      params: { path: { project, plan_id: id } },
      body: {
        body: {
          ...body,
          steps: body.steps.map((step) =>
            step.id === 1
              ? {
                  ...step,
                  done_when: "The run model stores its steps",
                  evidence: "api@abc1234: model added\nverify: pnpm test, exit 0, 40 passed",
                }
              : step,
          ),
        },
        area: "active",
      },
    }),
  );
  const { live, run } = await planRunUnderway(me, project, uniqueName("progress"), {
    dispatch: { plan_id: id, as_me: true },
  });
  await sendEvents(live, run.id, progressEvents());
  await uploadDiff(live, run.id, DIFF);
  return { project, run };
}

test("progress view: the run step by step, newest first, with its figures, evidence, trace and diff links, and the steps not started folded", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, run } = await progressRun(me);

  await page.setViewportSize({ width: 1280, height: 1000 });
  await open(page, `${runPath(project, run.id)}?view=progress`);
  const tabs = main(page).getByTestId("run-views");
  await expect(tabs.getByTestId("run-view-progress")).toHaveAttribute("aria-current", "page");
  await expect(tabs.getByTestId("run-view-diff-tab")).toBeVisible();

  const progress = main(page).getByTestId("progress-view");
  await expect(progress.getByTestId("run-so-far-text")).toContainText("1 of 4 steps are done");
  await expect(progress.getByTestId("run-so-far-text")).toContainText("Step 2");
  await expect(progress.getByTestId("run-so-far-text")).toContainText("1 commit");

  await expect(progress.getByTestId("agent-lanes-whole")).toBeVisible();
  await expect(progress.getByTestId("lane-step").first()).toHaveAttribute("data-step", "1");

  const cards = progress.getByTestId("progress-step");
  await expect(cards).toHaveCount(2);
  await expect(cards.nth(0)).toHaveAttribute("data-step", "2");
  await expect(cards.nth(0)).toHaveAttribute("data-status", "running");
  await expect(cards.nth(0).getByTestId("progress-live")).toBeVisible();
  await expect(cards.nth(0).getByTestId("step-so-far")).toBeVisible();

  const done = cards.nth(1);
  await expect(done).toHaveAttribute("data-step", "1");
  await expect(done).toHaveAttribute("data-status", "done");
  await expect(done.getByTestId("progress-step-time")).toBeVisible();
  await expect(done.getByTestId("progress-agent")).toHaveText("Model the run");
  await expect(done.getByTestId("progress-commit")).toContainText("abc1234");
  await expect(done.getByTestId("progress-verify")).toContainText("pnpm test, exit 0, 40 passed");
  await expect(done.getByTestId("progress-done-when")).toContainText("The run model stores its steps");
  await expect(done.getByTestId("progress-done-when")).toHaveAttribute("data-reached", "true");
  await expect(done.getByTestId("progress-diff")).toHaveAttribute("href", /diff/);
  await expect(done.getByTestId("progress-trace")).toBeVisible();

  const pending = progress.getByTestId("progress-pending");
  await expect(pending.getByTestId("progress-pending-step")).toHaveCount(2);
  await expect(pending).toContainText(PLAN_RUN_TITLES["3"]);

  await done.getByTestId("progress-trace").click();
  await expect(tabs.getByTestId("run-view-live")).toHaveAttribute("aria-current", "page");
  await expect(main(page).getByTestId("progress-view")).toHaveCount(0);
  await expect(page).not.toHaveURL(/view=progress/);

  await tabs.getByTestId("run-view-progress").click();
  await expect(page).toHaveURL(/view=progress/);
  await progress.getByTestId("progress-step").first().getByTestId("progress-live").click();
  await expect(tabs.getByTestId("run-view-live")).toHaveAttribute("aria-current", "page");
});

test("progress view on a phone: one column, no sideways scroll, 44 px targets and a message box pinned at the bottom saying who it goes to", async ({
  page,
  member,
}) => {
  const me = await member([{ role: "writer", maxLevel: "internal" }]);
  const { project, run } = await progressRun(me);

  await page.setViewportSize({ width: 375, height: 812 });
  await open(page, `${runPath(project, run.id)}?view=progress`);
  const progress = main(page).getByTestId("progress-view");
  await expect(progress.getByTestId("progress-step")).toHaveCount(2);

  expect(
    await page.evaluate(
      () =>
        document.documentElement.scrollWidth -
        document.documentElement.clientWidth,
    ),
  ).toBeLessThanOrEqual(0);

  const boxes = await progress.getByTestId("progress-step").evaluateAll((nodes) =>
    nodes.map((node) => {
      const { left, width } = node.getBoundingClientRect();
      return { left: Math.round(left), width: Math.round(width) };
    }),
  );
  expect(new Set(boxes.map((box) => box.left)).size).toBe(1);
  expect(new Set(boxes.map((box) => box.width)).size).toBe(1);

  for (const target of [
    main(page).getByTestId("run-view-live"),
    main(page).getByTestId("run-view-progress"),
    main(page).getByTestId("run-view-diff-tab"),
    progress.getByTestId("progress-live"),
    progress.getByTestId("progress-trace"),
    progress.getByTestId("progress-diff"),
    progress.getByTestId("progress-agent").first(),
  ]) {
    await target.scrollIntoViewIfNeeded();
    expect((await target.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  }

  const composer = progress.getByTestId("progress-composer");
  for (const where of ["top", "bottom"] as const) {
    await page.evaluate((to) => window.scrollTo(0, to === "top" ? 0 : document.body.scrollHeight), where);
    await expect(composer).toBeInViewport({ ratio: 1 });
  }
  await expect(composer).toContainText("main agent");
  const box = (await composer.boundingBox())!;
  expect(box.y + box.height).toBeGreaterThan(812 - 60);
});
