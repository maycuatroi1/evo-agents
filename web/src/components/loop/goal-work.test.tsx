// @vitest-environment jsdom
import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderVi } from "@/test/render";

import { GoalWorkCard } from "./goal-work";

describe("GoalWorkCard", () => {
  it("lists the problem, plans and tasks that serve a goal, each with a link and its status", () => {
    renderVi(
      <GoalWorkCard
        project="demo"
        problem={{ code: "P-1", title: "Searches find nothing", status: "open" }}
        opportunity={null}
        plans={[{ code: "fix-search", title: "Fix search", status: "active" }]}
        tasks={[{ code: "7", title: "Add a synonym list", status: "todo" }]}
        plansLink={null}
      />,
    );
    const rows = screen.getAllByTestId("goal-work-row");
    expect(rows.map((row) => row.getAttribute("data-kind"))).toEqual(["problem", "plan", "task"]);
    expect(within(rows[0]).getByRole("link", { name: "P-1" })).toHaveAttribute("href", "/p/demo/problems/P-1");
    expect(within(rows[1]).getByRole("link", { name: "fix-search" })).toHaveAttribute("href", "/p/demo/plans/fix-search");
    expect(within(rows[1]).getByTestId("goal-work-status")).toHaveTextContent("Đang làm");
    expect(within(rows[2]).getByTestId("goal-work-status")).toHaveTextContent("todo");
  });

  it("says nothing is linked yet", () => {
    renderVi(<GoalWorkCard project="demo" problem={null} opportunity={null} plans={[]} tasks={[]} plansLink={null} />);
    expect(screen.getByTestId("goal-work-empty")).toBeInTheDocument();
  });
});
