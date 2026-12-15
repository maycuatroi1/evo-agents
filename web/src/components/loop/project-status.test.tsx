// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, within } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/lib/api/client";
import { renderVi } from "@/test/render";

import { isBlocked, isRunning, ProjectStatus } from "./project-status";

const api = vi.hoisted(() => ({ answers: {} as Record<string, unknown> }));

vi.mock("@/lib/api/browser", () => ({
  browserApi: () =>
    createApiClient({
      baseUrl: "http://hub.test",
      fetch: async (request) => {
        const path = new URL(request.url).pathname;
        if (!(path in api.answers)) return Response.json({ error: "not_found", message: "no such thing" }, { status: 404 });
        return Response.json(api.answers[path]);
      },
    }),
}));

vi.mock("next/navigation", () => ({ usePathname: () => "/p/demo", useRouter: () => ({ push: vi.fn() }) }));

beforeAll(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});

function item(id: number, state: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    kind: "build",
    cycle: "development",
    state,
    reason: null,
    waiting: {},
    attempts: 0,
    failures: 0,
    owner: null,
    goal: "G1",
    claim: null,
    use_case: { code: "UC1", title: "Export" },
    task: null,
    plan: null,
    run: null,
    parent: null,
    root: id,
    hidden: [],
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    finished_at: null,
    ...extra,
  };
}

const figures = (failed: number, lost: number, done: number) => ({
  project: "demo",
  days: 7,
  first_day: "2026-12-08",
  last_day: "2026-12-14",
  by_day: [],
  total: { done, failed, lost, cancelled: 0 },
});

const goal = {
  project: "demo",
  code: "G1",
  number: 1,
  alias: null,
  revision: 1,
  statement: "Cut p90 build time",
  metric: { key: "build.p90", aggregate: "p90", window_days: 7, comparator: "<=", target: 60 },
  deadline: null,
  canvas: null,
  problem: null,
  rank: 1,
  owner: "octo",
  status: "active",
  close_reason: null,
  note: null,
  created_by: "octo",
  created_at: "2026-12-01T00:00:00Z",
};

function decision(id: number, project: string, asksYou: boolean) {
  return {
    id,
    project,
    run_id: 12,
    run_state: "waiting",
    plan_id: "fleet",
    plan_title: "Fleet rollout",
    step_key: "3",
    category: "deploy",
    question: `Deploy ${id} now?`,
    owner: "octo",
    asked_of: "octo",
    yours: asksYou,
    asks_you: asksYou,
    asked_at: "2026-12-14T01:00:00Z",
    parks_at: null,
  };
}

function setup(answers: Record<string, unknown>) {
  api.answers = {
    "/v1/projects/demo/loop/items": { project: "demo", items: [], more: false },
    "/v1/projects/demo/goals": [],
    "/v1/projects/demo/loop/goals": [],
    "/v1/me/overview": { open_decisions: [] },
    "/v1/projects/demo/runs/stats": figures(0, 0, 0),
    ...answers,
  };
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  renderVi(
    <QueryClientProvider client={client}>
      <ProjectStatus project="demo" />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.answers = {};
});

describe("item classes", () => {
  it("calls blocked a person's wait and a queued item with a reason, and nothing else", () => {
    expect(isBlocked({ state: "waiting_human", reason: null })).toBe(true);
    expect(isBlocked({ state: "queued", reason: "concurrency" })).toBe(true);
    expect(isBlocked({ state: "queued", reason: null })).toBe(false);
    expect(isBlocked({ state: "running", reason: null })).toBe(false);
    expect(isRunning({ state: "running" })).toBe(true);
  });
});

describe("ProjectStatus", () => {
  it("counts running, blocked, needs you and the 7-day failures in one frame, each a link", async () => {
    setup({
      "/v1/projects/demo/loop/items": {
        project: "demo",
        items: [item(1, "running"), item(2, "waiting_human", { reason: "person" }), item(3, "queued", { reason: "concurrency", waiting: { running: 2, max_running: 2, cycle: "development" } })],
        more: false,
      },
      "/v1/me/overview": { open_decisions: [decision(7, "demo", true), decision(8, "demo", false), decision(9, "other", true)] },
      "/v1/projects/demo/runs/stats": figures(2, 1, 7),
    });
    const frame = await screen.findByTestId("project-figures");
    expect(await within(frame).findByRole("link", { name: /Đang chạy/ })).toHaveTextContent("1");
    expect(within(frame).getByTestId("figure-blocked")).toHaveTextContent("2");
    expect(within(frame).getByTestId("figure-needs-you")).toHaveTextContent("1");
    expect(within(frame).getByRole("link", { name: /Cần bạn/ })).toHaveAttribute("href", "/inbox?project=demo");
    const failed = await within(frame).findByTestId("figure-failed");
    expect(await within(failed).findByText("3")).toBeInTheDocument();
    expect(within(failed).getByRole("link")).toHaveAttribute("href", "/p/demo/insights?days=7");
  });

  it("lists the goal with its progress, the blocked work with what it waits for, and the asks of this project only", async () => {
    setup({
      "/v1/projects/demo/goals": [goal],
      "/v1/projects/demo/loop/goals": [{ code: "G1", value: 90, reached: false, items: {} }],
      "/v1/projects/demo/loop/items": { project: "demo", items: [item(3, "queued", { reason: "concurrency", waiting: { running: 2, max_running: 2, cycle: "development" } })], more: false },
      "/v1/me/overview": { open_decisions: [decision(7, "demo", true), decision(9, "other", true)] },
    });
    const goals = await screen.findByTestId("status-goals");
    expect(within(goals).getByTestId("status-goal-link")).toHaveAttribute("href", "/p/demo/goals/G1");
    expect(within(goals).getByTestId("goal-progress")).toBeInTheDocument();
    const blocked = await screen.findByTestId("status-blocked");
    expect(within(blocked).getByTestId("status-item-link")).toHaveAttribute("href", "/p/demo/loop/items/3");
    const asks = await screen.findByTestId("status-asks");
    expect(within(asks).getAllByTestId("status-ask-link").map((link) => link.getAttribute("href"))).toEqual(["/inbox?decision=7"]);
  });

  it("calls a goal past its deadline overdue, not active, as the Goals list does", async () => {
    setup({
      "/v1/projects/demo/goals": [{ ...goal, deadline: "2026-10-01" }],
      "/v1/projects/demo/loop/goals": [{ code: "G1", value: 90, reached: false, items: {}, overdue_since: "2026-10-01" }],
    });
    const goals = await screen.findByTestId("status-goals");
    await expect.poll(() => within(goals).getByTestId("goal-status").getAttribute("data-status")).toBe("overdue");
    expect(within(goals).getByTestId("goal-status")).toHaveTextContent("2026-10-01");
  });

  it("says nothing about running, blocked or asks when there are none, and says so when no goal is set", async () => {
    setup({});
    expect(await screen.findByTestId("status-goals-empty")).toBeInTheDocument();
    expect(screen.queryByTestId("status-running")).toBeNull();
    expect(screen.queryByTestId("status-blocked")).toBeNull();
    expect(screen.queryByTestId("status-asks")).toBeNull();
    expect(await within(screen.getByTestId("figure-failed")).findByText("0")).toBeInTheDocument();
  });
});
