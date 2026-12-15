// @vitest-environment jsdom
import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { Route } from "next";

import { renderVi } from "@/test/render";

import { GoalStatusCell } from "./badges";
import { OpenItems } from "./goal-parts";

describe("overdue goals", () => {
  it("shows Overdue since the deadline instead of active, and links the Inbox to who is asked", () => {
    renderVi(<GoalStatusCell project="demo" goal={{ status: "active", close_reason: null }} overdueSince="2026-10-01" asked />);
    expect(screen.getByTestId("goal-status")).toHaveAttribute("data-status", "overdue");
    expect(screen.getByTestId("goal-status")).toHaveTextContent("2026-10-01");
    expect(screen.getByTestId("goal-overdue-link")).toHaveAttribute("href", "/inbox?project=demo");
  });

  it("keeps the stored status and no link for a goal not overdue or a viewer not asked", () => {
    renderVi(<GoalStatusCell project="demo" goal={{ status: "active", close_reason: null }} overdueSince={null} asked />);
    expect(screen.getByTestId("goal-status")).toHaveAttribute("data-status", "active");
    expect(screen.queryByTestId("goal-overdue-link")).toBeNull();
  });

  it("gives no inbox link to a viewer who is not asked", () => {
    renderVi(<GoalStatusCell project="demo" goal={{ status: "active", close_reason: null }} overdueSince="2026-10-01" asked={false} />);
    expect(screen.getByTestId("goal-status")).toHaveAttribute("data-status", "overdue");
    expect(screen.queryByTestId("goal-overdue-link")).toBeNull();
  });

  it("says how many items are done and links the goal's work when none is open", () => {
    renderVi(<OpenItems items={{ done: 3 }} doneHref={"/p/demo/goals/G-1#goal-work" as Route} />);
    expect(screen.getByTestId("goal-done-link")).toHaveAttribute("href", "/p/demo/goals/G-1#goal-work");
    expect(screen.getByTestId("goal-done-link")).toHaveTextContent("3");
  });
});
