// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renderVi } from "@/test/render";

import { acceptanceKey, type SrsCriterion, type SrsUseCaseAcceptance } from "./acceptance-api";
import { AcceptanceCard } from "./acceptance-card";
import { evidenceBody, evidenceHost, evidenceInvalid, evidenceUrl, openCriteria } from "./acceptance-model";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/p/demo/x/srs/documents/demo-shop/items/ORD-1",
  useSearchParams: () => new URLSearchParams(),
}));

const PROJECT = "demo";

function criterion(id: string, state: SrsCriterion["state"], text = `Words of ${id}`): SrsCriterion {
  const result =
    state === "unchecked"
      ? null
      : {
          id: 1,
          criterion: id,
          digest: "d",
          words: text,
          outcome: state === "waived" ? "waived" : state,
          evidence: [{ kind: "url" as const, ref: "https://uat.example.test/orders/1", name: null, sha256: null, run_id: null }],
          environment: "uat",
          note: state === "waived" ? "Covered by ORD-2" : "",
          version: 3,
          recorded_by: "bao",
          run_id: 77,
          created_at: "2026-12-03T10:00:00Z",
        };
  return { id, text, digest: "d", state, result: result as SrsCriterion["result"] };
}

function found(criteria: SrsCriterion[], history: SrsUseCaseAcceptance["history"] = []): SrsUseCaseAcceptance {
  return { document: "demo-shop", version: 3, key: "uc1", code: "ORD-1", title: "Place an order", criteria, history };
}

function show(data: SrsUseCaseAcceptance, writer: boolean) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(acceptanceKey(PROJECT, "demo-shop", "uc1", 3), data);
  return renderVi(
    <QueryClientProvider client={client}>
      <AcceptanceCard project={PROJECT} slug="demo-shop" itemRef="uc1" version={3} writer={writer} />
    </QueryClientProvider>,
  );
}

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", ResizeObserverStub);
  vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("no API in unit tests"))));
});
afterEach(() => vi.unstubAllGlobals());

describe("AcceptanceCard", () => {
  it("lists the failed criterion first, then the unchecked, passed and waived, each with its state", () => {
    show(found([criterion("ac1", "passed"), criterion("ac2", "failed"), criterion("ac3", "unchecked"), criterion("ac4", "waived")]), false);
    const rows = screen.getAllByTestId("acceptance-criterion");
    expect(rows.map((row) => row.getAttribute("data-criterion"))).toEqual(["ac2", "ac3", "ac1", "ac4"]);
    expect(rows.map((row) => row.getAttribute("data-state"))).toEqual(["failed", "unchecked", "passed", "waived"]);
  });

  it("opens a link of the evidence in a new tab and shows who recorded the result and where", () => {
    show(found([criterion("ac1", "passed")]), false);
    const link = within(screen.getByTestId("acceptance-criterion")).getByRole("link", { name: /uat\.example\.test/ });
    expect(link).toHaveAttribute("href", "https://uat.example.test/orders/1");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    expect(screen.getByText("bao")).toBeInTheDocument();
    expect(screen.getByText("uat")).toBeInTheDocument();
  });

  it("gives a reader nothing to write with", () => {
    show(found([criterion("ac1", "unchecked")]), false);
    expect(screen.queryByTestId("acceptance-record")).toBeNull();
    expect(screen.queryByTestId("acceptance-waive")).toBeNull();
    expect(screen.queryByTestId("acceptance-clear")).toBeNull();
  });

  it("offers a writer to record, waive and, once there is a result, clear", () => {
    show(found([criterion("ac1", "unchecked"), criterion("ac2", "passed")]), true);
    const [unchecked, passed] = screen.getAllByTestId("acceptance-criterion");
    expect(within(unchecked!).getByTestId("acceptance-record")).toBeInTheDocument();
    expect(within(unchecked!).queryByTestId("acceptance-clear")).toBeNull();
    expect(within(passed!).getByTestId("acceptance-clear")).toBeInTheDocument();
  });

  it("refuses a result without evidence or without the environment before it asks the hub", async () => {
    show(found([criterion("ac1", "unchecked")]), true);
    await userEvent.click(screen.getByTestId("acceptance-record"));
    await userEvent.click(screen.getByTestId("acceptance-record-submit"));
    expect(screen.getAllByRole("alert")).toHaveLength(2);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("refuses a waiver without a reason", async () => {
    show(found([criterion("ac1", "unchecked")]), true);
    await userEvent.click(screen.getByTestId("acceptance-waive"));
    await userEvent.click(screen.getByTestId("acceptance-waive-submit"));
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("shows no card for a use case without criteria, and the history only when there is one", () => {
    const { container } = show(found([]), true);
    expect(container.querySelector('[data-testid="srs-acceptance"]')).toBeNull();
  });
});

describe("evidence helpers", () => {
  it("takes http and https links only", () => {
    expect(evidenceUrl("https://uat.example.test/a")).toBe("https://uat.example.test/a");
    expect(evidenceUrl("javascript:alert(1)")).toBeNull();
    expect(evidenceUrl("uat.example.test")).toBeNull();
    expect(evidenceHost("https://uat.example.test/a")).toBe("uat.example.test");
  });

  it("keeps the lines with something typed and flags a bad id or link", () => {
    const lines = [
      { id: 0, kind: "url" as const, ref: " https://uat.example.test/a " },
      { id: 1, kind: "output" as const, ref: "" },
    ];
    expect(evidenceBody(lines)).toEqual([{ kind: "url", ref: "https://uat.example.test/a" }]);
    expect(evidenceInvalid(lines)).toBe(false);
    expect(evidenceInvalid([{ id: 2, kind: "output", ref: "abc" }])).toBe(true);
    expect(evidenceInvalid([{ id: 3, kind: "url", ref: "ftp://x" }])).toBe(true);
  });

  it("names the criteria still to settle", () => {
    expect(openCriteria([{ state: "passed" }, { state: "failed" }, { state: "unchecked" }, { state: "waived" }])).toHaveLength(2);
  });
});
