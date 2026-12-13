// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { type Rule, ruleKeys } from "@/lib/rule-queries";
import { renderVi } from "@/test/render";

import { RulesPage } from "./rules-page";

const PROJECT = "northwind";

function rule(number: number, values: Partial<Rule> = {}): Rule {
  return {
    code: `R-${number}`,
    number,
    scope: "project",
    project: PROJECT,
    repo: null,
    path: null,
    owner: null,
    content: `Run the tests a change touches, case ${number}`,
    status: "active",
    source: "manual",
    source_ref: null,
    memory_id: null,
    label: {},
    author: "mai",
    revision: 1,
    recurrences: 0,
    note: null,
    written_by: "mai",
    created_at: "2026-11-20T08:00:00Z",
    written_at: "2026-11-20T08:00:00Z",
    ...values,
  };
}

function rendered(rules: Rule[]) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(ruleKeys.list(PROJECT), rules);
  return renderVi(
    <QueryClientProvider client={client}>
      <RulesPage project={PROJECT} initialError={null} />
    </QueryClientProvider>,
  );
}

describe("the rules list", () => {
  it("shows each rule's scope, status and recurrences, and filters them by status", async () => {
    rendered([
      rule(1, { recurrences: 3 }),
      rule(2, { scope: "repo", repo: "lumen-web", path: "src/api", status: "proposed" }),
      rule(3, { scope: "personal", project: null, owner: "mai", status: "retired" }),
    ]);
    const table = screen.getByTestId("rules-table");
    expect(within(table).getAllByTestId("rule-content").map((cell) => cell.getAttribute("data-rule"))).toEqual(["R-1", "R-2", "R-3"]);
    expect(within(table).getAllByTestId("rule-status").map((pill) => pill.textContent)).toEqual(["Đang áp dụng", "Đề xuất", "Đã thôi"]);
    expect(table).toHaveTextContent("repo:lumen-web:src/api");
    expect(table).toHaveTextContent("personal");
    await userEvent.click(within(screen.getByTestId("rule-statuses")).getByRole("button", { name: /Đề xuất/ }));
    expect(within(screen.getByTestId("rules-table")).getAllByTestId("rule-content").map((cell) => cell.getAttribute("data-rule"))).toEqual(["R-2"]);
  });

  it("points to Set up instead of a command when there is none", () => {
    rendered([]);
    expect(screen.getByTestId("rules-empty")).toHaveTextContent("Admin của dự án đặt quy tắc từ mục Thiết lập trong cài đặt dự án.");
  });
});
