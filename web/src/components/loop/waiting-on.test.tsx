// @vitest-environment jsdom
import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderVi } from "@/test/render";

import { WaitLines } from "./waiting-on";

describe("WaitLines", () => {
  it("says which repo's release branch the change is not in, with its pull request", () => {
    renderVi(<WaitLines waits={[{ on: "release_branch", repo: "northwind/shop", branch: "main", pr: 12 }]} />);
    expect(screen.getByText("Chưa vào main của northwind/shop, PR #12")).toBeInTheDocument();
  });

  it("says the branch is unread when the hub has not found the merge", () => {
    renderVi(<WaitLines waits={[{ on: "release_branch", repo: "northwind/shop", branch: null, pr: null }]} />);
    expect(screen.getByText("Chưa vào nhánh phát hành của northwind/shop")).toBeInTheDocument();
  });

  it("names the failed criteria and the unchecked ones, and those a member must sign", () => {
    renderVi(
      <WaitLines
        waits={[
          { on: "failed", criteria: ["ac2"] },
          { on: "acceptance", criteria: ["ac1", "ac3"], person: ["ac3"] },
        ]}
      />,
    );
    const list = screen.getByTestId("delivery-waits");
    expect(within(list).getByText("Hỏng: ac2")).toBeInTheDocument();
    expect(within(list).getByText("Chưa kiểm: ac1")).toBeInTheDocument();
    expect(within(list).getByText("Chờ kết luận của thành viên: ac3")).toBeInTheDocument();
  });

  it("shows nothing for a use case that waits on nothing", () => {
    renderVi(<WaitLines waits={[]} />);
    expect(screen.queryByTestId("delivery-waits")).toBeNull();
  });
});
